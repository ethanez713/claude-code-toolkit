"""Format the handoff report as the lines the CLI prints."""

import math

from report_const import VERDICT_MIN_N

def fmt_money(value):
    if value is None:
        return "n/a"
    return f"${value:.4f}"


def fmt_plain(value):
    if value is None:
        return "n/a"
    if isinstance(value, float) and math.isinf(value):
        return "∞"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def fmt_ratio(part, whole):
    if not whole:
        return "n/a"
    value = 100.0 * part / whole
    if abs(value - round(value)) < 1e-9:
        return f"{round(value):.0f}%"
    return f"{value:.1f}%"


def fmt_cal(value, count):
    shown = "n/a" if value is None else f"{value:.4g}"
    return f"{shown} (n={count})"


def render_lines(report, verdict_only):
    lines = render_body(report, verdict_only)
    if report.get("unpriced"):
        lines.append(report["unpriced"])
    return lines


def render_body(report, verdict_only):
    if verdict_only:
        lines = [
            f"{row['kind']} {row['verdict']}"
            for row in report["edit"]
            if row["n"] >= VERDICT_MIN_N and row["verdict"]
        ]
        lines.append(report["break_even"])
        lines.append(report["drop"])
        return lines
    lines = [
        "kind  n  merged_r1  merged_later  discarded  overhead_turns  "
        "overhead$  predicted$  saved$  saved%  grok%  R  verdict"
    ]
    if not report["edit"] and not report["consult"]:
        lines.append("(no finished jobs)")
    for row in report["edit"]:
        verdict = row["verdict"] or "—"
        lines.append(
            f"{row['kind']}  {row['n']}  {fmt_ratio(row['merged_r1'], row['n'])}  "
            f"{fmt_ratio(row['merged_later'], row['n'])}  {fmt_ratio(row['discarded'], row['n'])}  "
            f"{fmt_plain(row['overhead_turns'])}  {fmt_money(row['overhead'])}  "
            f"{fmt_money(row['predicted'])}  {fmt_money(row['saved'])}  {fmt_plain(row['saved_pct'])}  "
            f"{fmt_plain(row['grok_pct'])}  {fmt_plain(row['r'])}  {verdict}"
        )
    for row in report["consult"]:
        lines.append(
            f"consult  {row['kind']}  n={row['n']}  claude$ {fmt_money(row['claude'])}  "
            f"grok% {fmt_plain(row['grok_pct'])}"
        )
    cal = report["calibrations"]
    lines.append(f"claude % per $: {fmt_cal(cal['claude_per_dollar']['value'], cal['claude_per_dollar']['n'])}")
    lines.append(f"grok % per Mtok: {fmt_cal(cal['grok_per_mtok']['value'], cal['grok_per_mtok']['n'])}")
    lines.append(f"grok % per job-hour: {fmt_cal(cal['grok_per_hour']['value'], cal['grok_per_hour']['n'])}")
    lines.append(report["break_even"])
    lines.append(report["drop"])
    return lines
