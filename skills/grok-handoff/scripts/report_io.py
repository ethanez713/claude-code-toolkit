"""JSONL, timestamps, and price-file loading for the handoff report."""

import fcntl
import json
import os
from datetime import datetime, timezone

def load_prices(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if "models" not in data or "multipliers" not in data:
        raise SystemExit(f"prices missing models or multipliers: {path}")
    return data


def _num(source, key):
    if not isinstance(source, dict):
        return 0.0
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)

def parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def load_jsonl(path):
    rows = []
    if not path.is_file():
        return rows
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def append_jsonl(path, rows):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    lock_path = path.parent / (path.name + ".lock")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(payload)
        os.chmod(path, 0o600)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def load_events(state):
    rows = []
    for name in ("events.1.jsonl", "events.jsonl"):
        rows.extend(load_jsonl(state / name))
    rows.sort(key=lambda row: row.get("ts") or "")
    return rows
