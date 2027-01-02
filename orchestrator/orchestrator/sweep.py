"""Session endings whose last ask never got a user reply."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from orchestrator.config import Config, encoded_path
from orchestrator.projects import Project


PHRASES = ("needs you", "your call", "your check", "want me to", "let me know")
TAIL = 600
TAIL_BYTES = 256 * 1024


@dataclass
class Ending:
    project: str
    session: str
    transcript: Path
    ended: datetime
    reason: str
    snippet: str


def _parse_dt(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    normalised = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalised)
    except ValueError:
        if len(text) >= 10:
            try:
                day = date.fromisoformat(text[:10])
            except ValueError:
                return None
            return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _text_blocks(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    chunks = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            chunks.append(block["text"])
    return "\n".join(chunks)


def _row_text(row: dict) -> str:
    message = row.get("message")
    if not isinstance(message, dict):
        return ""
    return _text_blocks(message.get("content")).strip()


def _skipped(row: dict) -> bool:
    return bool(row.get("isSidechain") or row.get("isMeta"))


def _tail_lines(path: Path, size: int) -> tuple[list[bytes], bool]:
    """The whole lines in the file's last `size` bytes, and whether that is the entire file."""
    with path.open("rb") as handle:
        start = max(0, handle.seek(0, os.SEEK_END) - size)
        handle.seek(start)
        lines = handle.read().split(b"\n")
    return (lines if start == 0 else lines[1:]), start == 0


def _last_exchange(lines: list[bytes]) -> tuple[str | None, datetime | None, bool, datetime | None]:
    last_assistant = None
    last_assistant_at = None
    user_after = False
    ended = None
    for raw in lines:
        try:
            row = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        stamp = row.get("timestamp")
        if isinstance(stamp, str):
            ended = _parse_dt(stamp) or ended
        if _skipped(row):
            continue
        kind = row.get("type")
        if kind == "assistant":
            text = _row_text(row)
            if text:
                last_assistant = text
                last_assistant_at = ended
                user_after = False
        elif kind == "user" and _row_text(row) and last_assistant is not None:
            user_after = True
    return last_assistant, last_assistant_at, user_after, ended


def read_ending(path: Path) -> tuple[datetime | None, str, str] | None:
    """Return (ended, reason, snippet) when the latest assistant ask is unanswered."""
    size = TAIL_BYTES
    while True:
        try:
            lines, whole = _tail_lines(path, size)
        except OSError:
            return None
        last_assistant, last_assistant_at, user_after, ended = _last_exchange(lines)
        if last_assistant or whole:
            break
        size *= 8
    if not last_assistant or user_after:
        return None
    tail = last_assistant[-TAIL:]
    folded = tail.casefold()
    reason = None
    if "?" in tail:
        reason = "?"
    else:
        for phrase in PHRASES:
            if phrase in folded:
                reason = phrase
                break
    if reason is None:
        return None
    when = last_assistant_at or ended
    snippet = " ".join(tail.split())
    if len(snippet) > 160:
        snippet = snippet[:157] + "..."
    return when, reason, snippet


def _latest_transcript(directory: Path) -> Path | None:
    try:
        files = [item for item in directory.iterdir() if item.is_file() and item.suffix == ".jsonl"]
    except OSError:
        return None
    if not files:
        return None
    try:
        return max(files, key=lambda item: item.stat().st_mtime)
    except OSError:
        return None


def candidates_for(
    config: Config,
    projects: list[Project],
    last_ask: dict[str, datetime],
    acked: set[str],
) -> list[Ending]:
    today = config.today()
    found = []
    repo = config.repo_dir.resolve()
    for project in projects:
        try:
            if project.path.resolve() == repo:
                continue
        except OSError:
            continue
        directory = config.transcripts_dir / encoded_path(project.path)
        latest = _latest_transcript(directory)
        if latest is None:
            continue
        session = latest.stem
        if any(item and (session == item or session.startswith(item)) for item in acked):
            continue
        parsed = read_ending(latest)
        if parsed is None:
            continue
        ended, reason, snippet = parsed
        if ended is None:
            try:
                ended = datetime.fromtimestamp(latest.stat().st_mtime, timezone.utc)
            except OSError:
                continue
        age = (today - ended.astimezone().date()).days
        if age > config.sweep_days:
            continue
        asked = last_ask.get(project.name)
        if asked is not None and asked > ended:
            continue
        found.append(Ending(
            project=project.name,
            session=session,
            transcript=latest,
            ended=ended,
            reason=reason,
            snippet=snippet,
        ))
    found.sort(key=lambda item: (item.ended, item.project, item.session))
    return found
