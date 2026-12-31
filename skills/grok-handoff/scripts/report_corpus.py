"""Load main-conversation transcripts and price each assistant message once."""

import json
import re
from collections import Counter

from report_const import BASH_TOOLS, DOT, RESULT_TEXT_CAP, TOOL_RESULT_CAP
from report_cost import is_unpriced, message_cost
from report_git import iter_commits
from report_io import _num, parse_ts

FATAL_RE = re.compile(r"(?m)^(fatal:|error:)")

def discover_mains(root):
    """One transcript per session id.

    Renaming a project leaves the old directory in place, so the same session
    file can exist twice. The larger copy wins and each message is priced once.
    """
    if not root.is_dir():
        return []
    best = {}
    for proj in sorted(root.iterdir()):
        if not proj.is_dir():
            continue
        for path in sorted(proj.glob("*.jsonl")):
            if not path.is_file():
                continue
            prev = best.get(path.stem)
            if prev is None or path.stat().st_size > prev.stat().st_size:
                best[path.stem] = path
    return list(best.values())


def subagent_files(main):
    folder = main.with_suffix("") / "subagents"
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.jsonl") if p.is_file())

def tool_uses(message):
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    found = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        raw = block.get("input") if isinstance(block.get("input"), (dict, str)) else {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                raw = {}
        if not isinstance(raw, dict):
            raw = {}
        found.append({"name": block.get("name") or "", "id": block.get("id"), "input": raw})
    return found


def flatten_text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif "content" in item:
                    parts.append(flatten_text(item["content"]))
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if "content" in content:
            return flatten_text(content["content"])
    return ""


def is_bash(tool):
    return (tool.get("name") or "").lower() in BASH_TOOLS


def genuine_user(record):
    if record.get("type") != "user" or record.get("isSidechain") or record.get("isMeta"):
        return False
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("kind") == "task-notification":
        return False
    message = record.get("message")
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, list):
        if any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
            return False
        return bool(content)
    return isinstance(content, str) and bool(content.strip())


def result_error(text, is_error):
    if is_error:
        return True
    return bool(FATAL_RE.search(text or ""))


def marker_text(raw):
    return raw.replace("\\u00b7", DOT).replace("\\u00B7", DOT)


def empty_session(session_id):
    return {
        "id": session_id,
        "turns": [],
        "markers": [],
        "users": [],
        "results": {},
    }


def consume_file(path, prices, session, points, seen, commit_ids, unpriced):
    """Fold one jsonl file into ``session`` (None for a subagent file).

    A streamed assistant message is rewritten under one id; output tokens grow
    while input and cache counts repeat, so only the last line is priced.
    """
    latest = {}
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return
    with fh:
        for seq, raw in enumerate(fh, start=1):
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            if session is not None and "job " in raw:
                session["markers"].append((seq, marker_text(raw)[:RESULT_TEXT_CAP]))
            if session is not None and genuine_user(record):
                session["users"].append(seq)
            if session is not None:
                note_tool_result(session, record, seq, commit_ids)
            message = record.get("message")
            if record.get("type") != "assistant" or not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if not isinstance(usage, dict) or not usage:
                continue
            key = message.get("id") or record.get("uuid")
            if not key:
                continue
            sidechain = bool(record.get("isSidechain"))
            tools = tool_uses(message)
            if session is not None and not sidechain:
                note_commit_tools(tools, commit_ids)
            latest[key] = {
                "id": key,
                "seq": seq,
                "ts": parse_ts(record.get("timestamp")),
                "cwd": record.get("cwd"),
                "model": message.get("model"),
                "usage": usage,
                "tools": tools,
                "sidechain": sidechain,
                "output_tokens": int(_num(usage, "output_tokens")),
                "cost": message_cost(usage, message.get("model"), prices),
            }
    session_id = session["id"] if session is not None else None
    for item in latest.values():
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        if is_unpriced(item["model"], prices):
            unpriced[item["model"]] += 1
        if item["ts"] is not None and item["cost"]:
            points.append((item["ts"], item["cost"]))
        if session is None or item["sidechain"]:
            continue
        session["turns"].append({
            "key": (session_id, item["id"]),
            "id": item["id"],
            "seq": item["seq"],
            "ts": item["ts"],
            "cwd": item["cwd"],
            "cost": item["cost"],
            "output_tokens": item["output_tokens"],
            "tools": item["tools"],
        })


def note_commit_tools(tools, commit_ids):
    for tool in tools:
        if not is_bash(tool) or not tool.get("id"):
            continue
        command = tool["input"].get("command")
        if isinstance(command, str) and any(True for _ in iter_commits(command)):
            commit_ids.add(tool["id"])


def note_tool_result(session, record, seq, commit_ids):
    message = record.get("message")
    if not isinstance(message, dict):
        return
    content = message.get("content")
    blocks = content if isinstance(content, list) else []
    results = [block for block in blocks if isinstance(block, dict) and block.get("type") == "tool_result"]
    if not results:
        return
    parent = record.get("toolUseResult")
    parent_dict = parent if isinstance(parent, dict) else {}
    for block in results:
        tool_id = block.get("tool_use_id")
        if not tool_id or tool_id not in commit_ids:
            continue
        text = flatten_text(block.get("content"))
        if not text and isinstance(parent, str):
            text = parent
        if not text and parent_dict:
            text = (parent_dict.get("stdout") or "") + (parent_dict.get("stderr") or "")
        is_error = bool(block.get("is_error")) or bool(parent_dict.get("interrupted"))
        code = parent_dict.get("returnCode", parent_dict.get("exitCode"))
        if isinstance(code, int) and not isinstance(code, bool) and code != 0:
            is_error = True
        session["results"][tool_id] = {
            "text": text[:TOOL_RESULT_CAP],
            "is_error": is_error,
            "seq": seq,
            "ts": parse_ts(record.get("timestamp")),
        }


def load_corpus(root, prices):
    sessions = []
    points = []
    unpriced = Counter()
    seen = set()
    for main in discover_mains(root):
        session = empty_session(main.stem)
        commit_ids = set()
        consume_file(main, prices, session, points, seen, commit_ids, unpriced)
        session["turns"].sort(key=lambda turn: turn["seq"])
        sessions.append(session)
        for sub in subagent_files(main):
            consume_file(sub, prices, None, points, seen, set(), unpriced)
    return sessions, points, unpriced
