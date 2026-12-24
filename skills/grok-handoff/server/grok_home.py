"""Grok's own home directory, and the billing lines Grok writes to its log."""

import json
import os
import time
from pathlib import Path

BILLING_MSG = "billing: fetched credits config"


def grok_home():
    return Path(os.environ.get("GROK_HOME") or "~/.grok").expanduser()


def billing_log():
    return grok_home() / "logs" / "unified.jsonl"


def billing_log_size():
    try:
        return billing_log().stat().st_size
    except OSError:
        return 0


def utc_second(epoch):
    """The `ts` prefix format of unified.jsonl, to second resolution."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch))


def billing_lines(offset=0, since=""):
    """Each billing line past `offset` and not older than `since`, as pid, pct, start and end.

    Grok trims unified.jsonl in place, so the offset only narrows the read; `since` decides
    which lines are new.
    """
    if offset > billing_log_size():
        offset = 0
    try:
        with open(billing_log(), "rb") as fh:
            fh.seek(offset)
            chunk = fh.read()
    except OSError:
        return []
    lines = []
    for raw in chunk.splitlines():
        if BILLING_MSG.encode() not in raw:
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("msg") != BILLING_MSG:
            continue
        ts = rec.get("ts")
        if isinstance(ts, str) and ts[:19] < since:
            continue
        cfg = _dict(_dict(rec.get("ctx")).get("config"))
        period = _dict(cfg.get("currentPeriod"))
        lines.append({
            "pid": rec.get("pid"),
            "pct": cfg.get("creditUsagePercent"),
            "start": period.get("start"),
            "end": period.get("end"),
        })
    return lines


def _dict(value):
    return value if isinstance(value, dict) else {}
