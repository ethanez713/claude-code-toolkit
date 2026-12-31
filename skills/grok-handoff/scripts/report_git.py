"""Git helpers and ``git commit`` command parsing for the inline baseline."""

import os
import re
import subprocess
from datetime import timedelta
from pathlib import Path

from report_const import COMMIT_MATCH_S, SEPARATORS
from report_io import parse_ts

# Separators are their own tokens: `cd ~/repo; git commit` must not yield the path "~/repo;".
TOKEN_RE = re.compile(r"'[^']*'|\"[^\"]*\"|&&|\|\||[;|&]|[^\s;|&]+")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z0-9_]+)\1")
MESSAGE_RE = re.compile(
    r"(?:^|\s)(?:-[A-Za-z]*m|--message)(?:=|\s+)('(?:[^']*)'|\"(?:[^\"]*)\"|\S+)"
)
FILE_STDIN_RE = re.compile(r"(?:^|\s)(?:-F|--file)(?:=|\s+)-(?=\s|$)")
ENV_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
BRACKET_SHA_RE = re.compile(r"\[[^\s\]]+\s+([0-9a-f]{7,40})\]")
ONELINE_SHA_RE = re.compile(r"(?m)^\s*([0-9a-f]{7,40})\b")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

_TOPLEVEL = {}

def git_env():
    return os.environ | {"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat"}


def git_out(repo, *args):
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
            capture_output=True,
            text=True,
            timeout=30,
            env=git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def git_toplevel(path):
    if path in _TOPLEVEL:
        return _TOPLEVEL[path]
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=15,
            env=git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        _TOPLEVEL[path] = None
        return None
    if proc.returncode != 0:
        _TOPLEVEL[path] = None
        return None
    top = proc.stdout.strip()
    _TOPLEVEL[path] = top or None
    return _TOPLEVEL[path]


def discover_mains(root):
    """One transcript per session id.

    Renaming a project leaves the old directory in place, so the same session
    file can exist twice. The larger copy wins and each message is priced once.
    """
    if not root.is_dir():
        return []
    best = {}
    for proj in sorted(root.iterdir()):
        if not proj.is_dir():
            continue
        for path in sorted(proj.glob("*.jsonl")):
            if not path.is_file():
                continue
            prev = best.get(path.stem)
            if prev is None or path.stat().st_size > prev.stat().st_size:
                best[path.stem] = path
    return list(best.values())


def subagent_files(main):
    folder = main.with_suffix("") / "subagents"
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.jsonl") if p.is_file())


def unquote(token):
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        return token[1:-1]
    return token


def tokenize(text):
    return TOKEN_RE.findall(text)


def is_git_token(token):
    return Path(unquote(token)).name == "git"


def split_heredocs(command):
    lines = command.splitlines(keepends=True)
    kept = []
    bodies = []
    index = 0
    while index < len(lines):
        line = lines[index]
        match = HEREDOC_RE.search(line)
        if not match:
            kept.append(line)
            index += 1
            continue
        delim = match.group(2)
        indented = "<<-" in match.group(0)
        kept.append(line)
        index += 1
        body = []
        while index < len(lines):
            current = lines[index]
            check = current.rstrip("\r\n")
            if indented:
                check = check.lstrip("\t")
            if check == delim:
                index += 1
                break
            body.append(current)
            index += 1
        bodies.append("".join(body))
    return "".join(kept), bodies


def first_subject_line(text):
    if not text:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            return line
    return None


def commit_subject(stripped, bodies):
    if FILE_STDIN_RE.search(stripped) and bodies:
        return first_subject_line(bodies[0])
    messages = MESSAGE_RE.findall(stripped)
    if messages and not (unquote(messages[0]).startswith("$(") and bodies):
        return first_subject_line(unquote(messages[0]))
    if bodies:
        return first_subject_line(bodies[0])
    return None


def command_has_oneline(stripped):
    tokens = tokenize(stripped)
    for index, token in enumerate(tokens):
        if not is_git_token(token):
            continue
        window = [unquote(tok) for tok in tokens[index + 1:index + 14]]
        if "log" in window and "--oneline" in window:
            return True
    return False


def command_starts(tokens, index):
    cursor = index
    while cursor > 0:
        prev = unquote(tokens[cursor - 1])
        if ENV_ASSIGN_RE.match(prev):
            cursor -= 1
            continue
        return prev in SEPARATORS or prev in {"(", "{"}
    return True


def iter_commits(command):
    """Yield one dict per ``git commit`` outside heredoc bodies."""
    stripped, bodies = split_heredocs(command)
    tokens = tokenize(stripped)
    subject = commit_subject(stripped, bodies)
    oneline = command_has_oneline(stripped)
    index = 0
    while index < len(tokens):
        if not is_git_token(tokens[index]) or not command_starts(tokens, index):
            index += 1
            continue
        cursor = index + 1
        c_path = None
        found = False
        while cursor < len(tokens):
            bare = unquote(tokens[cursor])
            if bare == "commit":
                args = []
                end = cursor + 1
                while end < len(tokens) and unquote(tokens[end]) not in SEPARATORS:
                    args.append(tokens[end])
                    end += 1
                amend = any(
                    unquote(arg) == "--amend" or unquote(arg).startswith("--amend=")
                    for arg in args
                )
                cd_path = last_cd(tokens, index)
                yield {
                    "amend": amend,
                    "c_path": c_path,
                    "cd_path": cd_path,
                    "subject": subject,
                    "oneline": oneline,
                }
                index = end
                found = True
                break
            if bare == "-C" and cursor + 1 < len(tokens):
                c_path = unquote(tokens[cursor + 1])
                cursor += 2
                continue
            if bare.startswith("-C") and bare != "-C":
                c_path = bare[2:]
                cursor += 1
                continue
            if bare.startswith("-") or bare.startswith("--"):
                cursor += 1
                continue
            break
        if not found:
            index += 1


def last_cd(tokens, git_index):
    path = None
    index = 0
    while index < git_index:
        if unquote(tokens[index]) == "cd" and index + 1 < git_index:
            path = unquote(tokens[index + 1])
            index += 2
            continue
        index += 1
    return path


def resolve_dir(raw, cwd):
    if not raw:
        return cwd
    expanded = os.path.expanduser(raw)
    path = Path(expanded)
    if not path.is_absolute():
        base = Path(cwd) if cwd else Path(".")
        path = base / path
    return str(path)


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def rev_parse(repo, sha):
    out = git_out(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
    if not out:
        return None
    full = out.strip()
    if re.fullmatch(r"[0-9a-f]{40}", full):
        return full
    return None


def find_by_subject(repo, subject, when):
    if not subject or when is None:
        return None
    start = (when - timedelta(minutes=15)).isoformat()
    end = (when + timedelta(minutes=15)).isoformat()
    # HEAD may have moved off the branch that was committed.
    out = git_out(
        repo,
        "log",
        "--all",
        f"--since={start}",
        f"--until={end}",
        "--format=%H%x09%cI%x09%s",
    )
    if out is None:
        return None
    best = None
    best_gap = None
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) < 3 or parts[2] != subject:
            continue
        committed = parse_ts(parts[1])
        if committed is None:
            continue
        gap = abs((committed - when).total_seconds())
        if gap > COMMIT_MATCH_S:
            continue
        if best is None or gap < best_gap:
            best = parts[0]
            best_gap = gap
    return best


def resolve_sha(repo, invocation, result_text, result_ts):
    text = strip_ansi(result_text)
    for match in BRACKET_SHA_RE.finditer(text):
        full = rev_parse(repo, match.group(1))
        if full:
            return full
    if invocation["oneline"]:
        match = ONELINE_SHA_RE.search(text)
        if match:
            full = rev_parse(repo, match.group(1))
            if full:
                return full
    return find_by_subject(repo, invocation["subject"], result_ts)


def numstat(repo, sha):
    out = git_out(repo, "show", "--numstat", "--format=", sha)
    if out is None:
        return None
    files = added = deleted = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        plus, minus = parts[0], parts[1]
        if plus == "-" or minus == "-":
            files += 1
            continue
        if plus.isdigit() and minus.isdigit():
            files += 1
            added += int(plus)
            deleted += int(minus)
    return files, added, deleted
