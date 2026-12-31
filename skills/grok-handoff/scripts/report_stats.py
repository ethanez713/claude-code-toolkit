"""Calibrations, size-matched savings, verdicts, and the aggregate report."""

import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from report_const import (
    BREAK_EVEN_MIN_BASELINE,
    BREAK_EVEN_MIN_JOBS,
    CLAUDE_CAPTURE_MAX_S,
    DOT,
    MIN_CLAUDE_PAIRS,
    MIN_GROK_ROUNDS,
    SAME_REPO_BASELINE,
    SIZE_BAND,
    VERDICT_MIN_N,
)
from report_join import side_key
from report_io import parse_ts

def total_tokens(event):
    usage = event.get("usage")
    if isinstance(usage, dict) and not isinstance(usage.get("total_tokens"), bool):
        value = usage.get("total_tokens")
        if isinstance(value, (int, float)):
            return float(value)
    value = event.get("total_tokens")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def age_fresh(event):
    age = event.get("claude_captured_age_s")
    return isinstance(age, (int, float)) and not isinstance(age, bool) and age < CLAUDE_CAPTURE_MAX_S


def claude_calibration(ends, points):
    ordered = sorted(ends, key=lambda event: parse_ts(event.get("ts")) or datetime.min.replace(tzinfo=timezone.utc))
    rates = []
    for earlier, later in zip(ordered, ordered[1:]):
        if not age_fresh(earlier) or not age_fresh(later):
            continue
        before = earlier.get("claude_7d_pct")
        after = later.get("claude_7d_pct")
        if before is None or after is None or isinstance(before, bool) or isinstance(after, bool):
            continue
        if not isinstance(before, (int, float)) or not isinstance(after, (int, float)):
            continue
        if after - before < 1:
            continue
        start = parse_ts(earlier.get("ts"))
        end = parse_ts(later.get("ts"))
        if start is None or end is None or end <= start:
            continue
        dollars = sum(cost for ts, cost in points if start < ts <= end)
        # No priced tokens between the two reads: the pair has no rate.
        if dollars <= 0:
            continue
        rates.append((after - before) / dollars)
    if len(rates) < MIN_CLAUDE_PAIRS:
        return None, len(rates)
    return median(rates), len(rates)


def grok_qualifying(event):
    if not event.get("grok_fresh_before") or not event.get("grok_fresh_after"):
        return False
    if event.get("concurrent_jobs") != 1:
        return False
    if event.get("grok_foreign_billing") != 0:
        return False
    before = event.get("grok_pct_before")
    after = event.get("grok_pct_after")
    if isinstance(before, bool) or isinstance(after, bool):
        return False
    return isinstance(before, (int, float)) and isinstance(after, (int, float))


def grok_calibration(ends):
    """Pooled % per token.

    ``creditUsagePercent`` is a whole number, so one round's own delta is too
    coarse to price that round. Qualifying rounds only estimate the rate;
    every round is then priced from its tokens.
    """
    good = [event for event in ends if grok_qualifying(event)]
    count = len(good)
    if count < MIN_GROK_ROUNDS:
        return None, None, count
    tokens = sum(total_tokens(event) for event in good)
    delta = sum(event["grok_pct_after"] - event["grok_pct_before"] for event in good)
    duration = sum(float(event.get("duration_s") or 0) for event in good)
    per_token = delta / tokens if tokens > 0 else None
    per_hour = delta / duration * 3600 if duration > 0 else None
    return per_token, per_hour, count


def median(values):
    vals = [value for value in values if value is not None]
    if not vals:
        return None
    vals.sort(key=lambda value: (math.isinf(value), value))
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    left, right = vals[mid - 1], vals[mid]
    if math.isinf(left) or math.isinf(right):
        return math.inf
    return (left + right) / 2


def predicted_dollars(repo, changed, baselines):
    """Median cost of Claude's own commits of about this size.

    Cost per line is not a rate: it falls roughly 35x between a 10-line commit
    and a 1,000-line one, so a per-line median times the diff overstates large
    diffs several times over.
    """
    if not changed:
        return None

    def size(row):
        return (row.get("added") or 0) + (row.get("deleted") or 0)

    def in_band(rows):
        return [row for row in rows if changed / SIZE_BAND <= size(row) <= changed * SIZE_BAND]

    pool = [row for row in baselines if size(row) > 0 and (row.get("cost") or 0) > 0]
    if not pool:
        return None
    matched = in_band([row for row in pool if row.get("repo") == repo])
    if len(matched) < SAME_REPO_BASELINE:
        matched = in_band(pool)
    if len(matched) < SAME_REPO_BASELINE:
        nearest = sorted(pool, key=lambda row: abs(math.log(size(row) / changed)))
        matched = nearest[:SAME_REPO_BASELINE]
    return median([row["cost"] for row in matched])


def round_overhead(row):
    dollars = (row.get("handoff_cost") or 0) + (row.get("review_cost") or 0) + (row.get("result_cost") or 0)
    if row.get("mode") == "consult":
        turns = 2
    else:
        turns = 1 + int(row.get("review_turns") or 0)
    return dollars, turns


def job_exchange(saved, claude_pct, grok_pct, calibrations_ready):
    if not calibrations_ready or saved is None or grok_pct is None:
        return None
    if saved <= 0 or not claude_pct:
        return math.inf
    return grok_pct / claude_pct


def decide_verdict(count, merged, median_r):
    if count < VERDICT_MIN_N:
        return None
    enough = merged * 100 >= 70 * count
    low = merged * 100 < 50 * count
    # job_exchange is infinite for a job that saved Claude nothing.
    no_saving = median_r is not None and math.isinf(median_r)
    if low or no_saving:
        return "inline"
    if enough and median_r is not None:
        return "delegate"
    return "unchanged"


def break_even_text(overheads, per_turns, n_jobs, n_baseline):
    if n_baseline < BREAK_EVEN_MIN_BASELINE or n_jobs < BREAK_EVEN_MIN_JOBS:
        return "break-even: insufficient"
    if not overheads or not per_turns:
        return "break-even: insufficient"
    med_overhead = median(overheads)
    med_per_turn = median(per_turns)
    if med_overhead is None or not med_per_turn:
        return "break-even: insufficient"
    return f"break-even: {med_overhead / med_per_turn:.2f} tool calls"


def drop_line(unjoined, rounds, contaminated, joined_edit, baseline_bad, baseline_n, null_pct, foreign,
              repo_gone=0):
    return (
        f"unjoined {unjoined}/{rounds} {DOT} contaminated {contaminated}/{joined_edit} {DOT} "
        f"baseline unresolved {baseline_bad}/{baseline_n} {DOT} "
        f"null grok pct {null_pct}/{rounds} {DOT} foreign billing {foreign}/{rounds} {DOT} "
        f"repo gone {repo_gone}"
    )


def pct_null(event):
    return event.get("grok_pct_before") is None or event.get("grok_pct_after") is None


def foreign_billing(event):
    value = event.get("grok_foreign_billing")
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def finishes_by_job(events):
    finishes = {}
    for row in events:
        if row.get("event") == "job_finish" and row.get("job") is not None:
            finishes[row["job"]] = row
    return finishes


def ends_by_job(ends):
    by_job = defaultdict(list)
    for row in ends:
        if row.get("job") is not None:
            by_job[row["job"]].append(row)
    return by_job


def round_info_for(ends, side, grok_per_token):
    round_info = {}
    for event in ends:
        if event.get("job") is None or event.get("round") is None:
            continue
        key = (str(event["job"]), int(event["round"]))
        grok_pct = None if grok_per_token is None else total_tokens(event) * grok_per_token
        info = {"grok_pct": grok_pct, "tokens": total_tokens(event)}
        row = side.get(key)
        if row:
            info.update(row)
        round_info[key] = info
    return round_info


def finished_groups(by_job, finishes):
    edit_groups = defaultdict(list)
    consult_groups = defaultdict(list)
    for job, rounds in by_job.items():
        finish = finishes.get(job)
        if finish is None:
            continue
        kind = next((row.get("kind") for row in rounds if row.get("kind")), None) or "?"
        mode = next((row.get("mode") for row in rounds if row.get("mode")), None)
        action = finish.get("action")
        entry = {"job": job, "rounds": rounds, "finish": finish, "kind": kind, "mode": mode}
        if action == "consult" or mode == "consult":
            consult_groups[kind].append(entry)
        elif action in ("merge", "discard"):
            edit_groups[kind].append(entry)
    return edit_groups, consult_groups


def priced_merge(entry, side):
    action = entry["finish"].get("action")
    if action != "merge":
        return False
    for event in entry["rounds"]:
        row = side.get((str(event["job"]), int(event["round"])))
        # A contaminated or still-open window is not a measurement of the review.
        if row is None or row.get("contaminated") or row.get("closed") is False:
            return False
    return True


def job_sample_costs(job, side, baselines, claude_rate, grok_per_token, ready):
    dollars = 0.0
    turns = 0
    tokens = 0.0
    for event in job["rounds"]:
        row = side[(str(event["job"]), int(event["round"]))]
        part, part_turns = round_overhead(row)
        dollars += part
        turns += part_turns
        tokens += total_tokens(event)
    changed = (job["finish"].get("diff_added") or 0) + (job["finish"].get("diff_deleted") or 0)
    repo = Path(str(job["rounds"][0].get("repo") or "")).name
    pred = predicted_dollars(repo, changed, baselines)
    save = None if pred is None else pred - dollars
    claude_pct = None if save is None or claude_rate is None else save * claude_rate
    grok_pct = None if grok_per_token is None else tokens * grok_per_token
    return {
        "dollars": dollars,
        "turns": turns,
        "pred": pred,
        "save": save,
        "claude_pct": claude_pct,
        "grok_pct": grok_pct,
        "ratio": job_exchange(save, claude_pct, grok_pct, ready),
    }


def edit_kind_row(kind, jobs, side, baselines, claude_rate, grok_per_token, ready, overheads):
    merged_r1 = sum(
        1 for job in jobs
        if job["finish"].get("action") == "merge" and job["finish"].get("rounds") == 1
    )
    merged_later = sum(
        1 for job in jobs
        if job["finish"].get("action") == "merge" and job["finish"].get("rounds") != 1
    )
    discarded = sum(1 for job in jobs if job["finish"].get("action") == "discard")
    sample = [job for job in jobs if priced_merge(job, side)]
    oh_dollars = []
    oh_turns = []
    predicted = []
    saved = []
    saved_pct = []
    grok_pcts = []
    ratios = []
    for job in sample:
        costs = job_sample_costs(job, side, baselines, claude_rate, grok_per_token, ready)
        oh_dollars.append(costs["dollars"])
        oh_turns.append(costs["turns"])
        overheads.append(costs["dollars"])
        if costs["pred"] is not None:
            predicted.append(costs["pred"])
        if costs["save"] is not None:
            saved.append(costs["save"])
        if costs["claude_pct"] is not None:
            saved_pct.append(costs["claude_pct"])
        if costs["grok_pct"] is not None:
            grok_pcts.append(costs["grok_pct"])
        if costs["ratio"] is not None:
            ratios.append(costs["ratio"])
    count = len(jobs)
    merged = merged_r1 + merged_later
    return {
        "kind": kind,
        "n": count,
        "merged_r1": merged_r1,
        "merged_later": merged_later,
        "discarded": discarded,
        "overhead_turns": median(oh_turns),
        "overhead": median(oh_dollars),
        "predicted": median(predicted),
        "saved": median(saved),
        "saved_pct": median(saved_pct),
        "grok_pct": median(grok_pcts),
        "r": median(ratios),
        "verdict": decide_verdict(count, merged, median(ratios)),
    }


def edit_rows_for(edit_groups, side, baselines, claude_rate, grok_per_token, ready):
    edit_rows = []
    overheads = []
    for kind in sorted(edit_groups):
        edit_rows.append(edit_kind_row(
            kind, edit_groups[kind], side, baselines, claude_rate, grok_per_token, ready, overheads,
        ))
    return edit_rows, overheads


def consult_kind_row(kind, jobs, side, grok_per_token):
    claude_dollars = []
    grok_pcts = []
    for job in jobs:
        tokens = sum(total_tokens(event) for event in job["rounds"])
        if grok_per_token is not None:
            grok_pcts.append(tokens * grok_per_token)
        complete = True
        dollars = 0.0
        for event in job["rounds"]:
            row = side.get((str(event["job"]), int(event["round"])))
            if row is None:
                complete = False
                break
            part, _turns = round_overhead(row)
            dollars += part
        if complete:
            claude_dollars.append(dollars)
    return {
        "kind": kind,
        "n": len(jobs),
        "claude": median(claude_dollars),
        "grok_pct": median(grok_pcts),
    }


def consult_rows_for(consult_groups, side, grok_per_token):
    return [
        consult_kind_row(kind, consult_groups[kind], side, grok_per_token)
        for kind in sorted(consult_groups)
    ]


def drop_text(ends, side, baseline_unresolved, baseline_resolved, baseline_gone):
    well = [
        event for event in ends
        if event.get("job") is not None and event.get("round") is not None
    ]
    joined_edit = 0
    contaminated = 0
    for event in well:
        if (event.get("mode") or "edit") == "consult":
            continue
        row = side.get((str(event["job"]), int(event["round"])))
        if row is None:
            continue
        joined_edit += 1
        if row.get("contaminated"):
            contaminated += 1
    unjoined = sum(1 for event in well if (str(event["job"]), int(event["round"])) not in side)
    nulls = sum(1 for event in well if pct_null(event))
    foreign = sum(1 for event in well if foreign_billing(event))
    baseline_n = baseline_resolved + baseline_unresolved
    return drop_line(
        unjoined, len(well), contaminated, joined_edit,
        baseline_unresolved, baseline_n, nulls, foreign, baseline_gone,
    )


def aggregate(events, side_rows, baselines, points, baseline_unresolved, baseline_resolved,
              baseline_gone=0):
    ends = [row for row in events if row.get("event") == "job_end"]
    finishes = finishes_by_job(events)
    by_job = ends_by_job(ends)
    side = {side_key(row): row for row in side_rows}
    claude_rate, claude_n = claude_calibration(ends, points)
    grok_per_token, grok_per_hour, grok_n = grok_calibration(ends)
    ready = claude_rate is not None and grok_per_token is not None
    edit_groups, consult_groups = finished_groups(by_job, finishes)
    edit_rows, overheads = edit_rows_for(
        edit_groups, side, baselines, claude_rate, grok_per_token, ready,
    )
    per_turns = [
        row["cost"] / row["turns"]
        for row in baselines
        if row.get("turns")
    ]
    finished_edit = sum(len(jobs) for jobs in edit_groups.values())
    return {
        "edit": edit_rows,
        "consult": consult_rows_for(consult_groups, side, grok_per_token),
        "calibrations": {
            "claude_per_dollar": {"value": claude_rate, "n": claude_n},
            "grok_per_mtok": {
                "value": None if grok_per_token is None else grok_per_token * 1_000_000,
                "n": grok_n,
            },
            "grok_per_hour": {"value": grok_per_hour, "n": grok_n},
        },
        "break_even": break_even_text(overheads, per_turns, finished_edit, len(baselines)),
        "drop": drop_text(ends, side, baseline_unresolved, baseline_resolved, baseline_gone),
        "rounds": round_info_for(ends, side, grok_per_token),
        "baseline": baselines,
    }
