#!/usr/bin/env python3
"""One project at a time on a shared machine: the `turn` command and its PreToolUse gate.

    turn                         show whose turn it is
    turn start A B C             open a rota; nobody holds the turn yet
    turn give A                  hand the turn to A without typing into its tab
    turn watch                   hand the turn on, one project at a time, until done or stuck
    turn run -- CMD...           run a heavy command alone, once enough memory is free
    turn done A "what is left"   A is finished
    turn yield A "why"           A cannot go on now; it leaves the rota until `turn add A`
    turn add A | turn off        put a project back at the end | close the rota

`turn_gate.py hook` is wired on Bash in settings.json and does nothing while no rota is open.
Waiting is always the safe answer here: every check that cannot be settled refuses.
"""
from __future__ import annotations

import ctypes
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
ROOT = Path(os.environ.get("TURN_DIR", HOME / ".claude/worklog/turn"))
STATE = ROOT / "state.json"
MACHINE_LOCK = ROOT / "machine.lock"
PHONE_LOCK = ROOT.parent / "phone.lock"
NEED_MB = int(os.environ.get("TURN_NEED_MB", 3500))
RESOURCE_WAIT_SECONDS = 1800
POLL_SECONDS = 30
STALLED_SECONDS = 420
LONG_TURN_SECONDS = 4 * 3600

HEREDOC = re.compile(r"<<-?\s*'?\"?(\w+)'?\"?[^\n]*\n.*?\n\s*\1\b", re.S)
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.S)
SHELL_C = re.compile(r"\b(?:ba|z)?sh\s+-l?c\s+('[^']*'|\"(?:[^\"\\]|\\.)*\")", re.S)
REDIRECT = re.compile(r"\d?>&\d|&>")
ASSIGNMENTS = re.compile(r"^\s*(?:(?:do|then|else|time|exec|!|\{|\()\s+)*(?:[A-Za-z_]\w*=\S*\s*)*")
HEAVY = re.compile(
    r"(?:^|[\s/])(?:gradlew?|pytest|playwright|chrome-headless-shell|chromium|emulator)(?=\s|$)"
    r"|\bnpm\s+(?:run|test|ci|install)\b")
MENTIONS = re.compile(
    r"^(?:turn|git|pip|cat|head|tail|less|sed|awk|grep|rg|ls|find|wc|echo|printf|which|type|"
    r"command|cp|mv|rm|ln|mkdir|touch|chmod|ps|pgrep|pkill|kill|export|source|orch)\b")
READ_ONLY = re.compile(
    r"^(?:turn(?! run)|orch|cd|ls|cat|head|tail|sed -n|grep|rg|wc|date|free|echo|pwd|sort|uniq|cut|tr|"
    r"stat|du|df|ps|true|git (?:-C \S+ )?(?:status|log|diff|show))\b")
HEAVY_PROCESS = re.compile(r"gradle|kotlin.*daemon|chrome-headless|(?:^|[/ ])pytest|qemu-system")


def slug(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def segments(command: str) -> list[str]:
    code = QUOTED.sub("Q", REDIRECT.sub("", HEREDOC.sub("", command).replace("\\\n", " ")))
    return [s for s in (ASSIGNMENTS.sub("", part).strip() for part in re.split(r"[;&|\n]+", code)) if s]


def is_heavy(command: str) -> bool:
    code = HEREDOC.sub("", command)
    for inner in SHELL_C.finditer(code):
        before = code[:inner.start()].rsplit("\n", 1)[-1]
        if "turn run" not in before and is_heavy(inner.group(1)[1:-1]):
            return True
    return any(HEAVY.search(s) and not MENTIONS.match(s) for s in segments(command))


def is_read_only(command: str) -> bool:
    return all(READ_ONLY.match(s) for s in segments(command))


def refusal(state: dict | None, session_slug: str, command: str) -> str | None:
    if not state:
        return None
    rota = [*state["order"], *state["waiting"], *state["done"], *filter(None, [state["holder"]])]
    mine = next((p for p in rota if slug(HOME / p) == session_slug), None)
    if mine and mine != state["holder"] and not is_read_only(command):
        return (f"It is not {mine}'s turn; the machine and the phone belong to "
                f"{state['holder'] or 'nobody yet'}. Do not wait, poll or retry. Make sure your "
                "worklog says what is done and what is next, then end your reply. You will be "
                "started when your turn comes.")
    if is_heavy(command):
        return ("Builds, test suites and browsers run one at a time while a rota is open. "
                "Prefix this one: turn run -- <command>. It waits for the machine by itself; "
                "for several steps use: turn run -- bash -c '...'.")
    return None


def load() -> dict | None:
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return None


def save(state: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    fresh = STATE.with_suffix(".tmp")
    fresh.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")
    fresh.replace(STATE)


def available_mb() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


def heavy_processes() -> list[str]:
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            words = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        line = b" ".join(words).decode(errors="replace")
        # A waiting shell carries the command it will run later in its own arguments.
        if os.path.basename(line.split(" ", 1)[0]) in {"bash", "sh", "zsh", "claude", "tmux", "flock"}:
            continue
        if int(proc.name) != os.getpid() and "turn" not in line[:80] and HEAVY_PROCESS.search(line):
            found.append(f"{proc.name} {line[:90]}")
    return found


def blockers() -> list[str]:
    found = [f"still running: {p}" for p in heavy_processes()]
    if available_mb() < NEED_MB:
        found.append(f"only {available_mb()} MB of memory free, {NEED_MB} needed")
    return found


def run(command: list[str]) -> int:
    if not command:
        print("turn run needs a command", file=sys.stderr)
        return 2
    if os.environ.get("TURN_HELD"):
        return subprocess.call(command)
    ROOT.mkdir(parents=True, exist_ok=True)
    with MACHINE_LOCK.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deadline = time.monotonic() + RESOURCE_WAIT_SECONDS
        while found := blockers():
            if time.monotonic() > deadline:
                print("turn run gave up, nothing was started:", *found, sep="\n  ", file=sys.stderr)
                return 75
            time.sleep(10)

        def yield_to_the_sessions() -> None:
            os.nice(10)
            ctypes.CDLL(None).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG: no orphan without the lock
            # If memory still runs out, the kernel should take this job and not a session.
            Path("/proc/self/oom_score_adj").write_text("700")

        child = subprocess.Popen(command, env={**os.environ, "TURN_HELD": "1"},
                                 start_new_session=True, preexec_fn=yield_to_the_sessions)
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, lambda s, _f: os.killpg(child.pid, s))
        return child.wait()


def leave(project: str, note: str, field: str) -> int:
    state = load()
    if not state or state["holder"] != project:
        print(f"{project} does not hold the turn", file=sys.stderr)
        return 1
    if left := heavy_processes():
        print("Not released. Let these finish first:", *left, sep="\n  ", file=sys.stderr)
        return 1
    state[field][project] = note
    state["holder"] = state["since"] = None
    save(state)
    print(f"{project} released the turn. End your reply now.")
    return 0


def orch(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["orch", *args], capture_output=True, text=True, timeout=900)


def session_status(project: str) -> str:
    try:
        session = json.loads(orch("route", project, "--json").stdout)["session"]
    except (ValueError, KeyError, subprocess.SubprocessError):
        return "unknown"
    if session is None:
        return "gone"
    pane = subprocess.run(["tmux", "-S", session["socket"], "capture-pane", "-p", "-t", session["pane"]],
                          capture_output=True, text=True).stdout
    return "limit" if "Usage limit reached" in pane[-1500:] else session["status"]


PROMPT = (
    "It is {p}'s turn: you are the only session allowed to run anything, and the phone is yours. "
    "Trust the tree over your worklog and carry on from there. When you are finished, run: "
    "turn done {p} \"<one line>\". If only the user can unblock you, run: turn yield {p} \"<why>\". "
    "Then end your reply.")


def prompt(project: str) -> str:
    own = ROOT / "prompt.txt"
    return (own.read_text() if own.exists() else PROMPT).replace("{p}", project)


def not_free() -> str | None:
    if found := blockers():
        return "; ".join(found)
    with PHONE_LOCK.open("a") as phone:
        try:
            fcntl.flock(phone, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "the phone is in use"
    return None


def take(state: dict, project: str) -> None:
    state["order"].remove(project)
    state["holder"], state["since"] = project, int(time.time())
    save(state)


def give(project: str) -> int:
    state = load()
    why = "no rota" if not state else f"{state['holder']} holds the turn" if state["holder"] else (
        f"{project} is not in the rota" if project not in state["order"] else not_free())
    if why:
        print(why, file=sys.stderr)
        return 1
    take(state, project)
    return show()


def give_next() -> str | None:
    """Start the next project. Returns why it could not, or None."""
    state = load()
    project = state["order"][0]
    if why := not_free():
        return why
    route = json.loads(orch("route", project, "--json").stdout)
    if route["action"] in {"attend", "wait", "unreachable"}:
        return f"{project}'s tab is not ready to be started: {route['action']}"
    take(state, project)
    reset = route["action"] if route["action"] in {"clear", "compact"} else "none"
    sent = orch("deliver", project, prompt(project), "--reset", reset)
    if sent.returncode:
        return f"{project} holds the turn but was not started: {(sent.stderr or sent.stdout).strip()}"
    print(time.strftime("%H:%M"), f"started {project} ({reset})", flush=True)
    return None


def watch() -> int:
    quiet_since = blocked_since = None
    while True:
        state, now = load(), time.time()
        if not state:
            print("the rota was closed")
            return 0
        if state["holder"]:
            blocked_since = None
            # A frozen tab cannot notice that its own background job has finished.
            orch("wake", state["holder"])
            status = session_status(state["holder"])
            quiet_since = None if status in {"busy", "shell", "limit"} else quiet_since or now
            if quiet_since and now - quiet_since > STALLED_SECONDS:
                print(f"{state['holder']} stopped without releasing the turn (tab is {status})")
                return 1
            if now - state["since"] > LONG_TURN_SECONDS:
                print(f"{state['holder']} has had the turn for four hours")
                return 1
        elif not state["order"]:
            print("rota empty.", f"Waiting: {state['waiting']}" if state["waiting"] else "All done.")
            return 0
        elif why := give_next():
            blocked_since = blocked_since or now
            if load()["holder"] or now - blocked_since > RESOURCE_WAIT_SECONDS or "tab is not ready" in why:
                print("needs a look:", why)
                return 1
        else:
            quiet_since = None
        time.sleep(POLL_SECONDS)


def show() -> int:
    state = load()
    if not state:
        print("No rota is open.")
        return 0
    held = f" since {time.strftime('%H:%M', time.localtime(state['since']))}" if state["since"] else ""
    print(f"turn:    {state['holder'] or 'nobody'}{held}")
    print(f"next:    {', '.join(state['order']) or '-'}")
    for name in ("waiting", "done"):
        for project, note in state[name].items():
            print(f"{name + ':':8} {project}: {note}")
    print(f"memory:  {available_mb()} MB free")
    for process in heavy_processes():
        print(f"running: {process}")
    return 0


def hook() -> int:
    try:
        event = json.loads(sys.stdin.read())
        why = refusal(load(), Path(event["transcript_path"]).parent.name, event["tool_input"]["command"])
    except (ValueError, KeyError, TypeError, OSError):
        return 0
    if why:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}))
    return 0


def main(argv: list[str]) -> int:
    verb, rest = (argv[0], argv[1:]) if argv else ("show", [])
    if verb == "hook":
        return hook()
    if verb == "run":
        return run(rest[1:] if rest[:1] == ["--"] else rest)
    if verb == "show":
        return show()
    if verb == "watch":
        return watch()
    if verb == "off":
        STATE.unlink(missing_ok=True)
        return show()
    if verb == "start" and rest:
        if load():
            print("a rota is already open", file=sys.stderr)
            return 1
        save({"holder": None, "since": None, "order": rest, "waiting": {}, "done": {}})
        return show()
    if verb == "give" and len(rest) == 1:
        return give(rest[0])
    if verb == "add" and len(rest) == 1 and (state := load()):
        state["waiting"].pop(rest[0], None)
        state["done"].pop(rest[0], None)
        if rest[0] not in [*state["order"], state["holder"]]:
            state["order"].append(rest[0])
        save(state)
        return show()
    if verb in {"done", "yield"} and len(rest) == 2:
        return leave(rest[0], rest[1], "done" if verb == "done" else "waiting")
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
