"""`orch api`: one JSON request on stdin, one JSON reply on stdout. What the Orca panel speaks."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date

from orchestrator import store
from orchestrator.board import answerable, clean_text, parse_day, parse_until, scan
from orchestrator.config import Config
from orchestrator.effort import effort_of
from orchestrator.projects import discover_projects, match_project, project_named
from orchestrator.sessions import SessionsUnknown, live_sessions
from orchestrator.store import BoardError, Item


STATE_OF_COLUMN = {"Answered": "answered", "Snoozed": "snoozed", "Backlog": "backlog"}


def _age(since: str, today: date) -> int:
    return max(0, (today - (parse_day(since) or today)).days)


def _stored_row(item: Item, today: date) -> dict:
    return {
        "ref": f"#{item.number}", "source": "item", "project": item.project, "kind": item.kind, "where": item.where,
        "state": "closed" if item.closed else STATE_OF_COLUMN.get(item.column(today), "waiting"),
        "since": item.since, "age": _age(item.since, today), "gate": item.gate, "unblocks": item.unblocks,
        "snoozedUntil": item.snoozed_until, "thread": item.thread, "asks": item.asks,
        **asdict(effort_of(item.kind, item.where, item.text, item.recommend, item.options)),
    }


def _computed_row(row: dict) -> dict:
    state = {"gate": "waiting", "git": "repo", "runnable": "runnable", "session": "session"}.get(row["source"], "other")
    return {
        "ref": row["id"], "source": row["source"], "project": row["project"], "kind": row["kind"], "where": row["where"],
        "state": state, "since": row["since"], "age": row["age"], "gate": row["gate"], "unblocks": None,
        "snoozedUntil": None, "thread": [], "asks": False,
        **asdict(effort_of(row["kind"], row["where"], row["text"])),
    }


def board(config: Config) -> dict:
    today = config.today()
    result = scan(config)
    stored = [item for item in store.open_items(config) if item.project not in config.parked]
    return {
        "items": [_stored_row(item, today) for item in stored]
        + [_computed_row(row) for row in result.items if row["source"] != "item"],
        "waiting": result.waiting,
    }


def _snooze(config: Config, ref: str, when: str | None) -> Item:
    until = parse_until(when, config.today()) if when else None
    if when and until is None:
        raise BoardError(f"bad date {when}")
    return store.snooze_until(config, answerable(config, ref), until)


def _place(config: Config, name: str) -> dict:
    """Where a project lives and which Claude sessions are open in it, for starting one there."""
    projects = discover_projects(config)
    project = project_named(projects, name)
    if project is None:
        raise BoardError(f"{name} has no folder on this computer, so there is nowhere to start")
    try:
        sessions = live_sessions(config)
    except SessionsUnknown as exc:
        raise BoardError(f"cannot tell whether a session is already open in {name}: {exc}") from exc
    return {
        "path": str(project.path),
        "git": (project.path / ".git").exists(),
        "live": [
            f"{session.name or 'unnamed'} ({session.status or 'unknown'})" for session in sessions
            if session.cwd and match_project(session.cwd, projects) == project
        ],
    }


def handle(config: Config, request: dict) -> dict:
    op, ref, text = request.get("op"), str(request.get("ref") or ""), str(request.get("text") or "")
    if op == "board":
        return {"ok": True, **board(config)}
    if op == "place":
        return {"ok": True, **_place(config, str(request.get("project") or ""))}
    if op in ("answer", "ask"):
        item = store.say(config, answerable(config, ref), clean_text(text), ask=op == "ask")
    elif op == "retract":
        item = store.retract(config, answerable(config, ref))
    elif op == "drop":
        item = store.close(config, answerable(config, ref))
    elif op == "reopen":
        item = store.reopen(config, int(ref.lstrip("#")))
    elif op == "snooze":
        item = _snooze(config, ref, request.get("until"))
    else:
        raise BoardError(f"unknown op {op}")
    return {"ok": True, "item": _stored_row(item, config.today())}
