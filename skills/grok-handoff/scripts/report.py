#!/usr/bin/env python3
"""Handoff measurement report.

Joins ``<state>/events.jsonl`` to main-conversation transcripts and to an inline
baseline of Claude's own commits. Prints per-kind savings, the exchange ratio,
and the pre-registered verdict. Derived rows are appended to ``claude_side.jsonl``
and ``baseline.jsonl`` so a later transcript purge still has them.
"""

import argparse
import os
import sys
from pathlib import Path

# Tests load this file by path, so sibling modules are not on sys.path yet.
_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from report_const import (  # noqa: E402
    BASH_TOOLS,
    BREAK_EVEN_MIN_BASELINE,
    BREAK_EVEN_MIN_JOBS,
    CLAUDE_CAPTURE_MAX_S,
    COMMIT_MATCH_S,
    DOT,
    FINISH_TOOL,
    HANDOFF_TOOL,
    HANDOFF_WINDOW_S,
    MIN_CLAUDE_PAIRS,
    MIN_GROK_ROUNDS,
    RESULT_TEXT_CAP,
    REVIEW_TURN_CAP,
    SAME_REPO_BASELINE,
    SEPARATORS,
    SIZE_BAND,
    TOOL_RESULT_CAP,
    VERDICT_MIN_N,
)
from report_corpus import (  # noqa: E402
    consume_file,
    discover_mains,
    empty_session,
    flatten_text,
    genuine_user,
    is_bash,
    load_corpus,
    marker_text,
    note_commit_tools,
    note_tool_result,
    result_error,
    subagent_files,
    tool_uses,
)
from report_cost import is_unpriced, message_cost, unpriced_line  # noqa: E402
from report_git import (  # noqa: E402
    command_has_oneline,
    command_starts,
    commit_subject,
    find_by_subject,
    first_subject_line,
    git_env,
    git_out,
    git_toplevel,
    is_git_token,
    iter_commits,
    last_cd,
    numstat,
    resolve_dir,
    resolve_sha,
    rev_parse,
    split_heredocs,
    strip_ansi,
    tokenize,
    unquote,
)
from report_io import (  # noqa: E402
    _num,
    append_jsonl,
    load_events,
    load_jsonl,
    load_prices,
    parse_ts,
)
from report_join import (  # noqa: E402
    base_key,
    cwd_in_repo,
    find_handoff,
    find_marker,
    first_turn_after,
    handoff_matches,
    is_finish_for,
    join_rounds,
    merge_new,
    other_grok_call,
    review_window,
    round_start,
    scan_baseline,
    side_key,
    window_has_grok,
)
from report_render import (  # noqa: E402
    fmt_cal,
    fmt_money,
    fmt_plain,
    fmt_ratio,
    render_body,
    render_lines,
)
from report_stats import (  # noqa: E402
    age_fresh,
    aggregate,
    break_even_text,
    claude_calibration,
    decide_verdict,
    drop_line,
    foreign_billing,
    grok_calibration,
    grok_qualifying,
    job_exchange,
    median,
    pct_null,
    predicted_dollars,
    round_overhead,
    total_tokens,
)


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="report.py")
    parser.add_argument("--verdict", action="store_true")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--transcripts", type=Path)
    parser.add_argument("--prices", type=Path)
    return parser.parse_args(argv)


def resolve_paths(args):
    state = args.state or Path(os.environ.get("GROK_MCP_STATE") or "~/.local/state/grok-mcp")
    transcripts = args.transcripts or Path(
        os.environ.get("GROK_MCP_TRANSCRIPTS") or "~/.claude/projects"
    )
    prices = args.prices or Path(
        os.environ.get("GROK_MCP_PRICES") or Path(__file__).resolve().parent / "prices.json"
    )
    return state.expanduser(), transcripts.expanduser(), prices.expanduser()


def build(state, transcripts, prices_path):
    prices = load_prices(prices_path)
    events = load_events(state)
    sessions, points, unpriced = load_corpus(transcripts, prices)
    computed_side = join_rounds(events, sessions)
    computed_base, unresolved, resolved, gone = scan_baseline(sessions)
    existing_side = load_jsonl(state / "claude_side.jsonl")
    existing_base = load_jsonl(state / "baseline.jsonl")
    side_rows, new_side = merge_new(
        existing_side,
        computed_side,
        side_key,
        persist_if=lambda row: row.get("closed") is not False,
    )
    base_rows, new_base = merge_new(existing_base, computed_base, base_key)
    # An open review is still growing; writing it would freeze a partial cost.
    append_jsonl(state / "claude_side.jsonl", new_side)
    append_jsonl(state / "baseline.jsonl", new_base)
    report = aggregate(events, side_rows, base_rows, points, unresolved, resolved, gone)
    report["unpriced"] = unpriced_line(unpriced)
    report["lines"] = render_lines(report, verdict_only=False)
    return report


def main(argv=None):
    args = parse_args(argv)
    state, transcripts, prices = resolve_paths(args)
    report = build(state, transcripts, prices)
    for line in render_lines(report, verdict_only=args.verdict):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
