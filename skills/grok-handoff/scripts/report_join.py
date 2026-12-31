"""Join handoff rounds to transcripts and scan Claude's own commits."""

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from report_const import (
    DOT,
    FINISH_TOOL,
    HANDOFF_TOOL,
    HANDOFF_WINDOW_S,
    REVIEW_TURN_CAP,
)
from report_corpus import is_bash, result_error
from report_git import (
    git_toplevel,
    iter_commits,
    numstat,
    resolve_dir,
    resolve_sha,
)
from report_io import parse_ts

def cwd_in_repo(cwd, repo_name):
    if not cwd or not repo_name:
        return False
    expanded = os.path.expanduser(str(cwd))
    # Edit events name the git toplevel; consult events name the cwd itself.
    if repo_name in Path(expanded).parts:
        return True
    top = git_toplevel(expanded)
    return bool(top) and Path(top).name == repo_name


def round_start(event):
    end = parse_ts(event.get("ts"))
    duration = event.get("duration_s")
    if end is None or isinstance(duration, bool) or not isinstance(duration, (int, float)):
        return None
    return end - timedelta(seconds=float(duration))


def handoff_matches(turn, event, start):
    if start is None or turn["ts"] is None:
        return False
    delta = (start - turn["ts"]).total_seconds()
    if delta < 0 or delta > HANDOFF_WINDOW_S:
        return False
    repo = Path(str(event.get("repo") or "")).name
    brief = event.get("brief_chars")
    if isinstance(brief, bool) or not isinstance(brief, int) or not repo:
        return False
    for tool in turn["tools"]:
        if tool["name"] != HANDOFF_TOOL:
            continue
        task = tool["input"].get("task")
        if not isinstance(task, str) or len(task) != brief:
            continue
        given = tool["input"].get("job")
        if given and given != event.get("job"):
            continue
        cwd = tool["input"].get("cwd")
        if cwd:
            if not cwd_in_repo(cwd, repo):
                continue
        elif given != event.get("job"):
            continue
        return True
    return False


def find_handoff(sessions, event, used):
    start = round_start(event)
    best = None
    best_delta = None
    for session in sessions:
        for turn in session["turns"]:
            if turn["key"] in used or not handoff_matches(turn, event, start):
                continue
            delta = (start - turn["ts"]).total_seconds()
            if best is None or delta < best_delta:
                best = (session, turn)
                best_delta = delta
    return best


def find_marker(session, after_seq, job, rnd):
    needle = f"job {job} r{rnd} {DOT}"
    for seq, text in session["markers"]:
        if seq > after_seq and needle in text:
            return seq
    return None


def is_finish_for(turn, job_id):
    return any(
        tool["name"] == FINISH_TOOL and tool["input"].get("job") == job_id
        for tool in turn["tools"]
    )


def other_grok_call(turns, job_id):
    for turn in turns:
        for tool in turn["tools"]:
            if tool["name"] not in (HANDOFF_TOOL, FINISH_TOOL):
                continue
            if tool["input"].get("job") != job_id:
                return True
    return False


def review_window(session, result_seq, job_id, next_seq):
    chosen = []
    for turn in session["turns"]:
        if turn["seq"] <= result_seq:
            continue
        if next_seq is not None and turn["seq"] >= next_seq:
            break
        chosen.append(turn)
        if is_finish_for(turn, job_id):
            break
    return chosen


def first_turn_after(session, seq):
    for turn in session["turns"]:
        if turn["seq"] > seq:
            return turn
    return None


def side_key(row):
    return (str(row["job"]), int(row["round"]))


def join_rounds(events, sessions):
    ends = [row for row in events if row.get("event") == "job_end" and row.get("job") is not None and row.get("round") is not None]
    ends.sort(key=lambda row: parse_ts(row.get("ts")) or datetime.min.replace(tzinfo=timezone.utc))
    claimed = []
    used = set()
    for event in ends:
        found = find_handoff(sessions, event, used)
        if not found:
            continue
        session, turn = found
        used.add(turn["key"])
        claimed.append({"event": event, "session": session, "turn": turn})
    by_job = defaultdict(list)
    for item in claimed:
        by_job[item["event"]["job"]].append(item)
    for items in by_job.values():
        items.sort(key=lambda item: int(item["event"]["round"]))
    rows = []
    for item in claimed:
        event = item["event"]
        session = item["session"]
        job = event["job"]
        rnd = int(event["round"])
        result_seq = find_marker(session, item["turn"]["seq"], job, rnd)
        if result_seq is None:
            continue
        mode = event.get("mode") or "edit"
        later = [
            other for other in by_job[job]
            if int(other["event"]["round"]) > rnd and other["session"]["id"] == session["id"]
        ]
        next_seq = later[0]["turn"]["seq"] if later else None
        if mode == "consult":
            # A consult has no review window: overhead is the handoff plus the
            # single turn that reads the result.
            reader = first_turn_after(session, result_seq)
            if reader is None:
                continue
            rows.append({
                "job": job,
                "round": rnd,
                "mode": mode,
                "kind": event.get("kind"),
                "sessionId": session["id"],
                "handoff_cost": item["turn"]["cost"],
                "handoff_output_tokens": item["turn"]["output_tokens"],
                "review_turns": 0,
                "review_cost": 0.0,
                "result_cost": reader["cost"],
                "contaminated": False,
                "closed": True,
            })
            continue
        window = review_window(session, result_seq, job, next_seq)
        finished = any(is_finish_for(turn, job) for turn in window)
        rows.append({
            "job": job,
            "round": rnd,
            "mode": mode,
            "kind": event.get("kind"),
            "sessionId": session["id"],
            "handoff_cost": item["turn"]["cost"],
            "handoff_output_tokens": item["turn"]["output_tokens"],
            "review_turns": len(window),
            "review_cost": sum(turn["cost"] for turn in window),
            "result_cost": 0.0,
            "contaminated": len(window) > REVIEW_TURN_CAP or other_grok_call(window, job),
            "closed": finished or next_seq is not None,
        })
    return rows


def window_has_grok(session, start_seq, end_seq):
    for turn in session["turns"]:
        if start_seq < turn["seq"] <= end_seq and any(
            (tool.get("name") or "").startswith("mcp__grok__") for tool in turn["tools"]
        ):
            return True
    return False


def scan_baseline(sessions):
    rows = []
    unresolved = 0
    resolved = 0
    gone = 0
    for session in sessions:
        calls = []
        for turn in session["turns"]:
            for tool in turn["tools"]:
                if not is_bash(tool):
                    continue
                command = tool["input"].get("command")
                if not isinstance(command, str):
                    continue
                result = session["results"].get(tool.get("id"))
                for invocation in iter_commits(command):
                    calls.append({
                        "turn": turn,
                        "command": command,
                        "invocation": invocation,
                        "result": result,
                    })
        calls.sort(key=lambda call: call["turn"]["seq"])
        previous_seq = 0
        for call in calls:
            invocation = call["invocation"]
            if invocation["amend"]:
                continue
            result = call["result"]
            if result is None or result_error(result["text"], result["is_error"]):
                continue
            turn = call["turn"]
            user_seq = 0
            for seq in session["users"]:
                if seq < turn["seq"]:
                    user_seq = seq
                else:
                    break
            start_seq = max(user_seq, previous_seq)
            previous_seq = turn["seq"]
            if window_has_grok(session, start_seq, turn["seq"]):
                continue
            raw_dir = invocation["c_path"] or invocation["cd_path"]
            folder = resolve_dir(raw_dir, turn["cwd"])
            # A deleted repo can never be sized; it says nothing about parse health.
            if folder and not os.path.isdir(folder):
                gone += 1
                continue
            top = git_toplevel(folder) if folder else None
            when = result["ts"] or turn["ts"]
            sha = resolve_sha(top, invocation, result["text"], when) if top else None
            if not top or not sha:
                unresolved += 1
                continue
            size = numstat(top, sha)
            if size is None:
                unresolved += 1
                continue
            files, added, deleted = size
            window = [item for item in session["turns"] if start_seq < item["seq"] <= turn["seq"]]
            resolved += 1
            rows.append({
                "sessionId": session["id"],
                "sha": sha,
                "repo": Path(top).name,
                "turns": len(window),
                "cost": sum(item["cost"] for item in window),
                "files": files,
                "added": added,
                "deleted": deleted,
            })
    return rows, unresolved, resolved, gone


def base_key(row):
    return (str(row.get("sessionId")), str(row.get("sha")))


def merge_new(existing, computed, key_fn, persist_if=None):
    have = {key_fn(row) for row in existing}
    fresh = []
    for row in computed:
        key = key_fn(row)
        if key in have:
            continue
        if persist_if is not None and not persist_if(row):
            continue
        have.add(key)
        fresh.append(row)
    merged = list(existing)
    seen = {key_fn(row) for row in existing}
    for row in computed:
        key = key_fn(row)
        if key in seen:
            continue
        seen.add(key)
        merged.append(row)
    return merged, fresh
