"""Waiting items in one private local file, shared by every session and the Orca panel."""

from __future__ import annotations

import fcntl
import json
import os
import re
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Iterator

from orchestrator.config import Config
from orchestrator.markers import atomic_write


KIND_COLUMN = {
    "decide": "Decide",
    "check": "Check",
    "event": "Next real use",
    "soak": "Over days",
    "desk": "Desk",
}
BACKLOG = "backlog"
KINDS = (*KIND_COLUMN, BACKLOG)
DAILY_COPIES = 14

USER = "user"
AGENT = "agent"

KEY_RE = re.compile(
    r"\b(?:gh[oprsu]_|github_pat_|sk-|xox[abp]-|AKIA|AIza)[A-Za-z0-9_-]{12,}|-----BEGIN ")


class BoardError(Exception):
    """A command that cannot be carried out, in words for the user."""


@dataclass
class Item:
    number: int
    project: str
    kind: str
    where: str
    text: str
    since: str
    updated: str
    gate: str | None = None
    unblocks: str | None = None
    snoozed_until: str | None = None
    recommend: str | None = None
    options: list[str] = field(default_factory=list)
    thread: list[dict] = field(default_factory=list)
    closed: str | None = None

    @property
    def unhandled(self) -> list[dict]:
        """The user's entries since the last agent note. A note puts the item back to waiting."""
        entries: list[dict] = []
        for entry in self.thread:
            entries = [] if entry["by"] == AGENT else [*entries, entry]
        return entries

    @property
    def answer(self) -> str | None:
        return " / ".join(entry["text"] for entry in self.unhandled) or None

    @property
    def asks(self) -> bool:
        return bool(self.unhandled) and bool(self.unhandled[-1].get("ask"))

    def snoozed(self, today: date) -> bool:
        try:
            return bool(self.snoozed_until) and today < date.fromisoformat(self.snoozed_until)
        except ValueError:
            return False

    def column(self, today: date) -> str:
        if self.answer:
            return "Answered"
        if self.kind == BACKLOG:
            return "Backlog"
        if self.snoozed(today):
            return "Snoozed"
        return KIND_COLUMN.get(self.kind, "Decide")

    def updated_at(self) -> datetime:
        return datetime.fromisoformat(self.updated)


def _read(config: Config) -> tuple[int, list[Item]]:
    try:
        data = json.loads(config.store_path.read_text(encoding="utf-8"))
        return int(data["next"]), [Item(**row) for row in data["items"]]
    except FileNotFoundError:
        return 1, []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Carrying on as if empty would let the next write replace every item.
        raise BoardError(f"cannot read {config.store_path} ({type(exc).__name__}); copies are in daily/ beside it") from exc


def _keep_daily_copy(config: Config) -> None:
    path = config.store_path
    if not path.exists():
        return
    folder = path.parent / "daily"
    copy = folder / f"{config.today().isoformat()}.json"
    if copy.exists():
        return
    folder.mkdir(mode=0o700, exist_ok=True)
    atomic_write(copy, path.read_bytes(), mode=0o600)
    for old in sorted(folder.glob("*.json"))[:-DAILY_COPIES]:
        old.unlink()


@contextmanager
def _locked(config: Config) -> Iterator[None]:
    folder = config.store_path.parent
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    with open(folder / ".lock", "w", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _write(config: Config, following: int, items: list[Item]) -> None:
    _keep_daily_copy(config)
    payload = json.dumps({"next": following, "items": [asdict(item) for item in items]}, indent=1, ensure_ascii=False)
    atomic_write(config.store_path, payload.encode("utf-8") + b"\n", mode=0o600)


def _stamp(config: Config) -> str:
    return config.now().astimezone().isoformat(timespec="seconds")


def _refuse_keys(*texts: str | None) -> None:
    if any(text and KEY_RE.search(text) for text in texts):
        raise BoardError("text contains what looks like a key or token; say where to find it instead")


def open_items(config: Config) -> list[Item]:
    return [item for item in _read(config)[1] if not item.closed]


def find(config: Config, number: int) -> Item:
    for item in open_items(config):
        if item.number == number:
            return item
    raise BoardError(f"no open item #{number}")


def create(config: Config, project: str, kind: str, text: str, **fields) -> Item:
    _refuse_keys(text, fields.get("recommend"), *(fields.get("options") or []))
    with _locked(config):
        number, items = _read(config)
        item = Item(
            number=number, project=project, kind=kind, text=text, updated=_stamp(config),
            **{"where": "anywhere", "since": config.today().isoformat(), **fields},
        )
        _write(config, number + 1, [*items, item])
    return item


@contextmanager
def _changing(config: Config, number: int) -> Iterator[Item]:
    with _locked(config):
        following, items = _read(config)
        item = next((row for row in items if row.number == number), None)
        if item is None:
            raise BoardError(f"no item #{number}")
        yield item
        item.updated = _stamp(config)
        _write(config, following, items)


def _require_open(item: Item) -> None:
    if item.closed:
        raise BoardError(f"no open item #{item.number}")


def say(config: Config, number: int, text: str, by: str = USER, ask: bool = False) -> Item:
    _refuse_keys(text)
    with _changing(config, number) as item:
        _require_open(item)
        entry = {"by": by, "text": text, "at": _stamp(config)}
        item.thread.append({**entry, "ask": True} if ask else entry)
    return item


def retract(config: Config, number: int) -> Item:
    """Take back the user's last entry, unless an agent has replied to it."""
    with _changing(config, number) as item:
        _require_open(item)
        if not item.unhandled:
            raise BoardError(f"#{number} has no answer to take back")
        item.thread.pop()
    return item


def close(config: Config, number: int) -> Item:
    with _changing(config, number) as item:
        _require_open(item)
        item.closed = _stamp(config)
    return item


def reopen(config: Config, number: int) -> Item:
    with _changing(config, number) as item:
        item.closed = None
    return item


def snooze_until(config: Config, number: int, until: date | None) -> Item:
    with _changing(config, number) as item:
        _require_open(item)
        item.snoozed_until = until.isoformat() if until else None
    return item
