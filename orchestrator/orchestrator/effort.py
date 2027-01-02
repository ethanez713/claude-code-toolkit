"""What answering an item takes, read from its kind, place and leading `[Type · N min]` tag."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


TAG_RE = re.compile(r"^\[([^\]]*)\]\s*")
MINUTES_RE = re.compile(r"(\d+)\s*min")
HOURS_RE = re.compile(r"(\d+)\s*h\b")
RECOMMEND_RE = re.compile(r"\brecommend(?:ed|ation)?:?\s+(yes|no)\b", re.IGNORECASE)
NUMBERED_RE = re.compile(r"(?:^|\s)\d\)\s+")
LABEL_END_RE = re.compile(r"[:.?;(]")


@dataclass
class Effort:
    group: str
    hint: str
    minutes: int | None
    body: str
    recommend: str | None
    options: list[str] = field(default_factory=list)


def _group(kind: str, where: str, hint: str) -> str:
    if kind in ("event", "soak"):
        return "later"
    if kind == "decide":
        return "know" if hint.lower().startswith("fact") else "answer"
    return "phone" if "phone" in where.lower() else "desk"


def _minutes(hint: str) -> int | None:
    if match := MINUTES_RE.search(hint):
        return int(match.group(1))
    if match := HOURS_RE.search(hint):
        return int(match.group(1)) * 60
    return None


def _numbered_options(body: str) -> list[str]:
    parts = NUMBERED_RE.split(body)[1:]
    labels = [LABEL_END_RE.split(part, maxsplit=1)[0].strip() for part in parts]
    return labels if len(labels) > 1 and all(labels) else []


def effort_of(kind: str, where: str, text: str, recommend: str | None = None, options: list[str] | None = None) -> Effort:
    tag = TAG_RE.match(text)
    hint = tag.group(1) if tag else ""
    body = text[tag.end():] if tag else text
    found = RECOMMEND_RE.search(body) if kind == "decide" else None
    return Effort(
        group=_group(kind, where, hint),
        hint=hint,
        minutes=_minutes(hint),
        body=body,
        recommend=recommend or (found.group(1).capitalize() if found else None),
        # Numbered text in any other kind is a list of steps, not of choices.
        options=options or (_numbered_options(body) if kind == "decide" else []),
    )
