"""Assemble, number, and render the board, and apply the item commands."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from orchestrator import store
from orchestrator.config import Config
from orchestrator.markers import (
    Marker,
    atomic_write,
    delete_line,
    marker_id,
    parse_worklog,
    read_text,
    runnable_steps,
)
from orchestrator.plans import parse_plan, runnable_rows
from orchestrator.projects import (
    discover_projects,
    git_facts,
    match_project,
    project_named,
    read_worklog_files,
)
from orchestrator.sessions import SessionsUnknown, live_sessions
from orchestrator.store import AGENT, BACKLOG, KIND_COLUMN, KINDS, BoardError, Item
from orchestrator.sweep import candidates_for


SECTIONS = (
    "Right now",
    "Decide",
    "Check",
    "Next real use",
    "Over days",
    "Desk",
    "Answered, awaiting pick-up",
    "Runnable",
    "Running",
    "Session endings to review",
)
WAITING = set(SECTIONS[:6])
WHEN_RE = re.compile(r"^(\d+)d$")


CommandError = BoardError


@dataclass
class ScanResult:
    text: str
    items: list[dict] = field(default_factory=list)
    waiting: int = 0
    snoozed: int = 0
    backlog: int = 0
    orphans: list[str] = field(default_factory=list)


@dataclass
class Footer:
    backlog: int
    orphans: list[str]
    sessions_known: bool
    parked: tuple[str, ...] = ()


def _empty_state() -> dict:
    return {
        "counted_at": None,
        "first_seen": {},
        "snooze": {},
        "acked": [],
        "items": [],
        "waiting": 0,
    }


def _state_path(config: Config) -> Path:
    return config.state_dir / "board.json"


def load_state(config: Config) -> dict:
    path = _state_path(config)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return _empty_state()
    if not isinstance(data, dict):
        return _empty_state()
    state = _empty_state()
    if isinstance(data.get("first_seen"), dict):
        state["first_seen"] = {str(key): str(value) for key, value in data["first_seen"].items()}
    if isinstance(data.get("snooze"), dict):
        state["snooze"] = {str(key): str(value) for key, value in data["snooze"].items()}
    if isinstance(data.get("acked"), list):
        state["acked"] = [str(item) for item in data["acked"] if isinstance(item, str) and item]
    if isinstance(data.get("items"), list):
        state["items"] = [item for item in data["items"] if isinstance(item, dict)]
    if isinstance(data.get("counted_at"), str):
        state["counted_at"] = data["counted_at"]
    if isinstance(data.get("waiting"), int):
        state["waiting"] = data["waiting"]
    return state


def save_state(config: Config, state: dict) -> None:
    config.state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(config.state_dir, 0o700)
    payload = json.dumps(state, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    atomic_write(_state_path(config), payload, mode=0o600)


def parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def parse_until(token: str, today: date) -> date | None:
    text = token.strip()
    match = WHEN_RE.fullmatch(text)
    if match:
        try:
            return today + timedelta(days=int(match.group(1)))
        except OverflowError:
            return None
    return parse_day(text)


def _recent(path: Path, today: date, days: int) -> bool:
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime).date()
    except OSError:
        return False
    return (today - modified).days <= days


def _section_for_marker(marker: Marker) -> str:
    if marker.mark == "a":
        return "Answered, awaiting pick-up"
    return KIND_COLUMN.get(marker.kind, "Decide")


def _base_item(item_id: str, section: str, project: str, kind: str, where: str, text: str, source: str) -> dict:
    return {
        "id": item_id,
        "section": section,
        "project": project,
        "kind": kind,
        "where": where,
        "text": text,
        "source": source,
        "since": "",
        "age": 0,
        "number": None,
        "worklog": None,
        "line": None,
        "gate": None,
        "session": None,
        "transcript": None,
        "reason": None,
    }


def _stamp(item: dict, explicit: str | None, state: dict, today: date) -> None:
    parsed = parse_day(explicit)
    state["first_seen"].setdefault(item["id"], today.isoformat())
    if parsed is None:
        parsed = parse_day(state["first_seen"].get(item["id"])) or today
    item["since"] = parsed.isoformat()
    item["age"] = max(0, (today - parsed).days)


def _stored_item(stored: Item, today: date) -> dict:
    section = "Answered, awaiting pick-up" if stored.answer else KIND_COLUMN.get(stored.kind, "Decide")
    text = f"{stored.text} → {stored.answer}" if stored.answer else stored.text
    item = _base_item(f"#{stored.number}", section, stored.project, stored.kind, stored.where, text, "item")
    item["number"] = stored.number
    item["gate"] = stored.gate
    item["since"] = stored.since
    item["age"] = max(0, (today - (parse_day(stored.since) or today)).days)
    return item


def _collect(config: Config, state: dict) -> tuple[list[dict], int, Footer]:
    today = config.today()
    projects = discover_projects(config)
    files, orphans = read_worklog_files(config, projects)
    try:
        sessions = live_sessions(config)
        sessions_known = True
    except SessionsUnknown:
        sessions = []
        sessions_known = False
    busy_paths = set()
    for session in sessions:
        if session.status != "busy" or not session.cwd:
            continue
        project = match_project(session.cwd, projects)
        if project is not None:
            busy_paths.add(project.path)

    stored = store.open_items(config)
    items = [
        _stored_item(row, today) for row in stored
        if row.answer or not (row.kind == BACKLOG or row.snoozed(today))
    ]
    snoozed = sum(1 for row in stored if row.column(today) == "Snoozed")
    backlog = sum(1 for row in stored if row.column(today) == "Backlog")
    asked_gates = {(row.project, row.gate) for row in stored if row.gate}
    last_ask: dict[str, datetime] = {}
    for row in stored:
        last_ask[row.project] = max(row.updated_at(), last_ask.get(row.project, row.updated_at()))

    for worklog in files:
        text = read_text(worklog.path)
        if text is None:
            continue
        try:
            parsed = parse_worklog(text)
        except (ValueError, re.error):
            continue
        project = worklog.project
        name = project.name if project is not None else worklog.stem
        backlog += parsed.backlog
        for marker in parsed.markers:
            if marker.gate:
                asked_gates.add((name, marker.gate))
            item = _base_item(
                marker_id(name, marker.text),
                _section_for_marker(marker),
                name,
                marker.kind,
                marker.where,
                marker.text,
                "worklog",
            )
            item["worklog"] = str(worklog.path)
            item["line"] = marker.line
            item["gate"] = marker.gate
            _stamp(item, marker.since, state, today)
            items.append(item)
        if not _recent(worklog.path, today, config.runnable_days):
            continue
        if project is not None and project.path in busy_paths:
            continue
        for step in runnable_steps(parsed.steps):
            step_key = step.step_id or marker_id(name, step.body).split("#", 1)[1]
            item = _base_item(
                f"{name}#step-{step_key}",
                "Runnable",
                name,
                "run",
                "worklog",
                step.body,
                "runnable",
            )
            item["worklog"] = str(worklog.path)
            _stamp(item, None, state, today)
            items.append(item)

    for project in projects:
        plan_text = read_text(project.path / "docs" / "plans" / "README.md")
        if plan_text is not None:
            plan = parse_plan(plan_text)
            for row in plan.open_gates:
                if (project.name, row.gate) in asked_gates:
                    continue
                item = _base_item(
                    f"{project.name}#{row.gate}",
                    "Check",
                    project.name,
                    "check",
                    "phone",
                    row.text,
                    "gate",
                )
                item["gate"] = row.gate
                _stamp(item, None, state, today)
                items.append(item)
            for row in [] if project.path in busy_paths else runnable_rows(plan):
                item = _base_item(
                    f"{project.name}#row-{row.row_id}",
                    "Runnable",
                    project.name,
                    "run",
                    "plan",
                    row.text,
                    "runnable",
                )
                _stamp(item, None, state, today)
                items.append(item)
        if project.name in config.no_git_check or project.path in busy_paths:
            continue
        dirty, ahead = git_facts(project.path, config.git_timeout)
        if dirty:
            item = _base_item(
                f"{project.name}#git-dirty",
                "Desk",
                project.name,
                "desk",
                "desk",
                "Uncommitted changes",
                "git",
            )
            _stamp(item, None, state, today)
            items.append(item)
        if ahead:
            item = _base_item(
                f"{project.name}#git-ahead",
                "Desk",
                project.name,
                "desk",
                "desk",
                "Unpushed commits",
                "git",
            )
            _stamp(item, None, state, today)
            items.append(item)

    for session in sessions:
        if session.status not in {"waiting", "busy"}:
            continue
        project = match_project(session.cwd, projects) if session.cwd else None
        name = project.name if project is not None else (Path(session.cwd).name if session.cwd else "unknown")
        key = session.pid or session.session_id or "live"
        waiting = session.status == "waiting"
        item = _base_item(
            f"{name}#{'wait' if waiting else 'busy'}-{key}",
            "Right now" if waiting else "Running",
            name,
            "waiting" if waiting else "busy",
            "live",
            session.waiting_for or "Session is waiting" if waiting else session.name or "Session is busy",
            "session",
        )
        item["session"] = session.session_id
        _stamp(item, None, state, today)
        items.append(item)

    acked = set(state["acked"])
    for ending in candidates_for(config, projects, last_ask, acked):
        item = _base_item(
            f"{ending.project}#end-{ending.session}",
            "Session endings to review",
            ending.project,
            "sweep",
            "session",
            ending.snippet,
            "sweep",
        )
        item["session"] = ending.session
        item["transcript"] = str(ending.transcript)
        item["reason"] = ending.reason
        _stamp(item, ending.ended.date().isoformat(), state, today)
        items.append(item)
    items = [item for item in items if item["project"] not in config.parked]
    return items, snoozed, Footer(backlog, sorted(orphans), sessions_known, config.parked)


def _apply_snooze(items: list[dict], state: dict, today: date) -> tuple[list[dict], int]:
    kept = []
    hidden = 0
    active = {}
    for key, value in state["snooze"].items():
        until = parse_day(value)
        if until is not None and today < until:
            active[key] = until.isoformat()
    state["snooze"] = active
    for item in items:
        if item["id"] in active:
            hidden += 1
            continue
        kept.append(item)
    return kept, hidden


def _arrange(items: list[dict]) -> list[dict]:
    ordered = []
    for section in SECTIONS:
        group = sorted(
            (item for item in items if item["section"] == section),
            key=lambda item: (item["since"], item["id"]),
        )
        ordered.extend(group)
    return ordered


def render(items: list[dict], snoozed: int, footer: Footer) -> str:
    lines: list[str] = []
    for section in SECTIONS:
        group = [item for item in items if item["section"] == section]
        if not group:
            continue
        lines.append(section)
        for item in group:
            lines.append(
                f"{item['id']}  {item['project']}  {item['kind']}  {item['where']}  {item['text']}  {item['age']}d"
            )
        lines.append("")
    last = f"snoozed {snoozed} · backlog {footer.backlog} · orphans: {', '.join(footer.orphans) or 'none'}"
    if footer.parked:
        last += f" · parked: {', '.join(footer.parked)}"
    if not footer.sessions_known:
        last += " · live sessions: unknown"
    lines.append(last)
    return "\n".join(lines).rstrip() + "\n"


def _survey(config: Config) -> tuple[dict, list[dict], int, Footer]:
    """Collect the visible items and update the count, leaving the numbered board alone."""
    state = load_state(config)
    items, snoozed_stored, footer = _collect(config, state)
    # Collecting takes seconds, so another command can have snoozed or acknowledged meanwhile.
    latest = load_state(config)
    for key in ("snooze", "acked", "items"):
        state[key] = latest[key]
    visible, hidden = _apply_snooze(items, state, config.today())
    state["waiting"] = sum(1 for item in visible if item["section"] in WAITING)
    state["counted_at"] = config.now().astimezone().isoformat(timespec="seconds")
    return state, visible, hidden + snoozed_stored, footer


def scan(config: Config) -> ScanResult:
    state, visible, hidden, footer = _survey(config)
    visible = _arrange(visible)
    text = render(visible, hidden, footer)
    state["items"] = visible
    save_state(config, state)
    status = text.encode("utf-8")
    atomic_write(config.status_path, status, mode=0o600)
    return ScanResult(
        text=text, items=visible, waiting=state["waiting"], snoozed=hidden,
        backlog=footer.backlog, orphans=footer.orphans,
    )


def _cache_fresh(state: dict, config: Config) -> bool:
    stamp = state.get("counted_at")
    if not isinstance(stamp, str):
        return False
    try:
        counted = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    if counted.tzinfo is None:
        counted = counted.astimezone()
    age = (config.now().astimezone() - counted).total_seconds()
    return age <= config.count_ttl_seconds


def count_waiting(config: Config) -> int:
    state = load_state(config)
    if not _cache_fresh(state, config):
        state, _visible, _hidden, _footer = _survey(config)
        save_state(config, state)
    return state["waiting"]


def resolve_ref(config: Config, ref: str) -> dict:
    state = load_state(config)
    if not state["items"]:
        scan(config)
        state = load_state(config)
    token = ref.strip()
    if token.isdigit():
        token = f"#{token}"
    matches = [item for item in state["items"] if item.get("id") == token]
    if len(matches) > 1:
        raise CommandError(f"{len(matches)} items share the id {ref}")
    if matches:
        return matches[0]
    raise CommandError(f"no item {ref}")


def clean_text(text: str, name: str = "text") -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        raise CommandError(f"empty {name}")
    return cleaned


def answerable(config: Config, ref: str) -> int:
    """The stored item behind a ref. A plan gate is filed as an item the first time it is answered."""
    token = ref.strip().lstrip("#")
    if token.isdigit():
        return store.find(config, int(token)).number
    row = resolve_ref(config, ref)
    if row["source"] == "worklog":
        raise CommandError("still a worklog line; run `orch import` first")
    if row["source"] != "gate":
        raise CommandError("computed from the project; change the project instead")
    for item in store.open_items(config):
        if (item.project, item.gate) == (row["project"], row["gate"]):
            return item.number
    return store.create(
        config, row["project"], "check", row["text"], where=row["where"], gate=row["gate"], since=row["since"],
    ).number


def answer(config: Config, ref: str, text: str) -> ScanResult:
    cleaned = clean_text(text)
    store.say(config, answerable(config, ref), cleaned)
    return scan(config)


def note(config: Config, ref: str, text: str) -> ScanResult:
    cleaned = clean_text(text)
    store.say(config, answerable(config, ref), cleaned, by=AGENT)
    return scan(config)


def done(config: Config, ref: str) -> ScanResult:
    if not ref.strip().lstrip("#").isdigit() and resolve_ref(config, ref)["source"] == "gate":
        raise CommandError("a plan gate; mark it passed in the plan instead")
    store.close(config, answerable(config, ref))
    return scan(config)


def snooze(config: Config, ref: str, when: str) -> ScanResult:
    until = parse_until(when, config.today())
    if until is None:
        raise CommandError(f"bad date {when}")
    if ref.strip().lstrip("#").isdigit():
        store.snooze_until(config, answerable(config, ref), until)
        return scan(config)
    item = resolve_ref(config, ref)
    state = load_state(config)
    state["snooze"][item["id"]] = until.isoformat()
    save_state(config, state)
    return scan(config)


def add(
    config: Config, project_name: str, kind: str, where: str, text: str, unblocks: str | None = None,
    gate: str | None = None, recommend: str | None = None, options: list[str] | None = None,
) -> ScanResult:
    if kind not in KINDS:
        raise CommandError(f"bad kind {kind}: use one of {', '.join(KINDS)}")
    project = project_named(discover_projects(config), project_name)
    store.create(
        config, project.name if project else project_name, kind, clean_text(text),
        where=clean_text(where, "where"),
        unblocks=clean_text(unblocks, "unblocks") if unblocks else None,
        gate=clean_text(gate, "gate") if gate else None,
        recommend=clean_text(recommend, "recommend") if recommend else None,
        options=[clean_text(option, "option") for option in options or []],
    )
    return scan(config)


def project_view(config: Config, name: str) -> str:
    """Every open item of one project, with the answers waiting for an agent to apply."""
    project = project_named(discover_projects(config), name)
    wanted = project.name if project else name
    today = config.today()
    items = [item for item in store.open_items(config) if item.project == wanted]
    lines = []
    for item in sorted(items, key=lambda row: (not row.answer, row.number)):
        lines.append(f"#{item.number}  {item.column(today)}  {item.where}  {item.text}")
        said = "question" if item.asks else "answer"
        for label, value in (("gate", item.gate), ("unblocks", item.unblocks), (said, item.answer)):
            if value:
                lines.append(f"    {label}: {value}")
    return "\n".join(lines or [f"nothing open for {wanted}"]) + "\n"


@dataclass
class Leftover:
    path: Path
    line: str
    project: str
    kind: str
    text: str
    meta: dict
    answer: str | None = None
    problem: str | None = None


def _leftovers(config: Config) -> list[Leftover]:
    """Worklog lines that belong in the store: markers, and open steps under a findings heading."""
    state = load_state(config)
    files, _orphans = read_worklog_files(config, discover_projects(config))
    found = []
    for worklog in files:
        text = read_text(worklog.path)
        if text is None:
            continue
        parsed = parse_worklog(text)
        name = worklog.project.name if worklog.project else worklog.stem
        for marker in parsed.markers:
            key = marker_id(name, marker.text)
            problem = None
            if marker.malformed or marker.kind not in KIND_COLUMN:
                problem = "malformed line"
            found.append(Leftover(worklog.path, marker.line, name, marker.kind, marker.text, {
                "where": marker.where,
                "since": marker.since or state["first_seen"].get(key) or config.today().isoformat(),
                "gate": marker.gate,
                "unblocks": marker.fields.get("unblocks"),
                "snoozed_until": state["snooze"].get(key),
            }, answer=marker.fields.get("answer") if marker.mark == "a" else None, problem=problem))
        for step in parsed.steps:
            if step.backlog and step.mark != "x":
                found.append(Leftover(worklog.path, step.line, name, BACKLOG, step.body, {
                    "where": "anywhere", "since": config.today().isoformat(),
                }))
    return found


def import_worklogs(config: Config, dry_run: bool = False) -> str:
    """Move leftover lines to the store, deleting each only once its item exists."""
    existing = {(item.project, item.text): item for item in store.open_items(config)}
    lines = []
    for leftover in _leftovers(config):
        label = f"{leftover.project}  {leftover.kind}  {leftover.text[:90]}"
        if leftover.problem:
            lines.append(f"left in {leftover.path.name} ({leftover.problem}): {label}")
            continue
        if dry_run:
            lines.append(f"would move: {label}")
            continue
        key = (leftover.project, " ".join(leftover.text.split()))
        try:
            item = existing.get(key) or store.create(config, leftover.project, leftover.kind, key[1], **leftover.meta)
            if leftover.answer and not item.answer:
                item = store.say(config, item.number, leftover.answer)
        except BoardError as exc:
            lines.append(f"left in {leftover.path.name} ({exc}): {label}")
            continue
        existing[key] = item
        if not delete_line(leftover.path, leftover.line):
            lines.append(f"#{item.number} created, but its line is gone from {leftover.path.name}: {label}")
            continue
        lines.append(f"#{item.number}  {label}")
    return "\n".join(lines or ["nothing to move"]) + "\n"


def acknowledge(config: Config, prefix: str) -> list[str]:
    token = prefix.strip()
    if not token:
        raise CommandError("missing session prefix")
    current = scan(config)
    matches = [
        item["session"]
        for item in current.items
        if item["source"] == "sweep" and item.get("session") and str(item["session"]).startswith(token)
    ]
    if not matches:
        raise CommandError(f"no session matches {prefix}")
    state = load_state(config)
    acked = set(state["acked"])
    acked.update(matches)
    state["acked"] = sorted(acked)
    save_state(config, state)
    scan(config)
    return matches
