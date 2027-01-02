"""Waiting items as GitHub issues in one private repo, with a private Project as their board."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from datetime import date, datetime

from orchestrator.config import Config


KIND_COLUMN = {
    "decide": "Decide",
    "check": "Check",
    "event": "Next real use",
    "soak": "Over days",
    "desk": "Desk",
}
BACKLOG = "backlog"
KINDS = (*KIND_COLUMN, BACKLOG)
TITLE_LENGTH = 80
# GitHub rejects about 40 card additions in one request as over its resource limit.
SYNC_BATCH = 10

NOTE_MARK = "<!-- orch note -->"
META_RE = re.compile(r"\n*<!-- orch (\{.*\}) -->\s*$", re.DOTALL)
UNBLOCKS_RE = re.compile(r"\n\nUnblocks: [^\n]*$")
TIME_HINT_RE = re.compile(r"^\[[^\]]*\]\s*")

PRIVATE_TEXT = (
    ("a private network address", re.compile(
        r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
        r"\.\d{1,3}\.\d{1,3}(?![\d.])")),
    ("what looks like a key or token", re.compile(
        r"\b(?:gh[oprsu]_|github_pat_|sk-|xox[abp]-|AKIA|AIza)[A-Za-z0-9_-]{12,}|-----BEGIN ")),
)

FETCH = """
query($owner:String!,$name:String!,$project:Int!,$cursor:String){
  repository(owner:$owner,name:$name){
    isPrivate
    issues(states:OPEN,first:100,after:$cursor){
      pageInfo{hasNextPage endCursor}
      nodes{
        id number title body url createdAt updatedAt
        labels(first:20){nodes{name}}
        comments(last:20){nodes{body}}
        projectItems(first:10){nodes{id project{id}
          fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name}}}}
      }
    }
  }
  user(login:$owner){projectV2(number:$project){
    id public
    field(name:"Status"){... on ProjectV2SingleSelectField{id options{id name}}}
  }}
}
"""


class BoardError(Exception):
    """GitHub could not be used: unreachable, misconfigured, or not private."""


@dataclass
class Issue:
    number: int
    node_id: str
    text: str
    project: str
    kind: str
    where: str
    since: str
    updated: str
    url: str
    gate: str | None = None
    unblocks: str | None = None
    snoozed_until: str | None = None
    answer: str | None = None
    item_id: str | None = None
    column: str | None = None

    def snoozed(self, today: date) -> bool:
        try:
            return bool(self.snoozed_until) and today < date.fromisoformat(self.snoozed_until)
        except ValueError:
            return False

    def wanted_column(self, today: date) -> str:
        if self.kind == BACKLOG:
            return "Backlog"
        if self.answer:
            return "Answered"
        if self.snoozed(today):
            return "Snoozed"
        return KIND_COLUMN.get(self.kind, "Decide")


@dataclass
class Snapshot:
    issues: list[Issue]
    project_id: str
    field_id: str
    options: dict[str, str]


def run_gh(path: str, payload: dict, method: str = "POST") -> dict:
    try:
        proc = subprocess.run(
            ["gh", "api", path, "--method", method, "--input", "-"],
            input=json.dumps(payload), capture_output=True, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BoardError(f"gh failed: {type(exc).__name__}") from exc
    if proc.returncode != 0:
        reason = (proc.stderr.strip() or "no message").splitlines()[0]
        raise BoardError(f"GitHub refused: {reason[:200]}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise BoardError("GitHub sent no JSON") from exc


def _call(config: Config, path: str, payload: dict, method: str = "POST") -> dict:
    return (config.gh_runner or run_gh)(path, payload, method)


def _graphql(config: Config, query: str, variables: dict) -> dict:
    reply = _call(config, "graphql", {"query": query, "variables": variables})
    if reply.get("errors") or not reply.get("data"):
        errors = reply.get("errors") or [{}]
        raise BoardError(f"GitHub refused: {errors[0].get('message', 'no data')}")
    return reply["data"]


def private_reason(text: str) -> str | None:
    for reason, pattern in PRIVATE_TEXT:
        if pattern.search(text):
            return reason
    return None


def title_of(text: str) -> str:
    plain = TIME_HINT_RE.sub("", text) or text
    if len(plain) <= TITLE_LENGTH:
        return plain
    return plain[:TITLE_LENGTH].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def body_of(text: str, meta: dict) -> str:
    kept = {key: value for key, value in meta.items() if value}
    # A ">" in the JSON could close the HTML comment early.
    encoded = json.dumps(kept, sort_keys=True).replace(">", "\\u003e")
    unblocks = f"\n\nUnblocks: {kept['unblocks']}" if "unblocks" in kept else ""
    return f"{text}{unblocks}\n\n<!-- orch {encoded} -->"


def split_body(body: str) -> tuple[str, dict]:
    body = body.replace("\r\n", "\n")
    match = META_RE.search(body)
    if not match:
        return body.strip(), {}
    try:
        meta = json.loads(match.group(1))
    except json.JSONDecodeError:
        meta = {}
    text = body[:match.start()]
    if meta.get("unblocks"):
        text = UNBLOCKS_RE.sub("", text)
    return text.strip(), {key: str(value) for key, value in meta.items()}


def _latest_answer(comments: list[str]) -> str | None:
    """The user's words since the last agent note. A note puts the item back to waiting."""
    words: list[str] = []
    for comment in comments:
        if NOTE_MARK in comment:
            words = []
        elif comment.strip():
            words.append(" ".join(comment.split()))
    return " / ".join(words) or None


def _issue(node: dict, project_id: str) -> Issue:
    labels = [label["name"] for label in node["labels"]["nodes"]]

    def labelled(prefix: str) -> str:
        return next((name[len(prefix):] for name in labels if name.startswith(prefix)), "?")

    text, meta = split_body(node["body"] or "")
    item = next((row for row in node["projectItems"]["nodes"] if row["project"]["id"] == project_id), None)
    return Issue(
        number=node["number"],
        node_id=node["id"],
        text=" ".join(text.split()) or node["title"],
        project=labelled("project:"),
        kind=labelled("kind:"),
        where=meta.get("where", "?"),
        since=meta.get("since") or node["createdAt"][:10],
        updated=node["updatedAt"],
        url=node["url"],
        gate=meta.get("gate"),
        unblocks=meta.get("unblocks"),
        snoozed_until=meta.get("snoozed_until"),
        answer=_latest_answer([comment["body"] for comment in node["comments"]["nodes"]]),
        item_id=item["id"] if item else None,
        column=(item["fieldValueByName"] or {}).get("name") if item else None,
    )


def fetch(config: Config) -> Snapshot:
    """Every open issue. Raises BoardError unless the repo and the Project are both private."""
    if "/" not in config.board_repo or not config.board_project:
        raise BoardError("board_repo and board_project are not set in orch.toml")
    owner, name = config.board_repo.split("/", 1)
    issues: list[Issue] = []
    cursor = None
    while True:
        data = _graphql(config, FETCH, {
            "owner": owner, "name": name, "project": config.board_project, "cursor": cursor,
        })
        repo, project = data["repository"], (data["user"] or {}).get("projectV2")
        if not repo or not project or not project.get("field"):
            raise BoardError("the board repo, its Project or the Project's Status field is missing")
        if not repo["isPrivate"] or project["public"]:
            raise BoardError(f"{config.board_repo} or its Project is public; make both private first")
        issues.extend(_issue(node, project["id"]) for node in repo["issues"]["nodes"])
        page = repo["issues"]["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor = page["endCursor"]
    field = project["field"]
    return Snapshot(issues, project["id"], field["id"], {row["name"]: row["id"] for row in field["options"]})


def sync_columns(config: Config, snapshot: Snapshot, today: date) -> None:
    """Put each issue's card in the column its labels and comments imply."""
    for start in range(0, len(snapshot.issues), SYNC_BATCH):
        batch = snapshot.issues[start:start + SYNC_BATCH]
        _add_missing_cards(config, snapshot, [issue for issue in batch if issue.item_id is None])
        _move_cards(config, snapshot, [issue for issue in batch if issue.column != issue.wanted_column(today)], today)


def _add_missing_cards(config: Config, snapshot: Snapshot, issues: list[Issue]) -> None:
    if not issues:
        return
    parts = [
        f'c{issue.number}:addProjectV2ItemById(input:{{projectId:$project,contentId:"{issue.node_id}"}}){{item{{id}}}}'
        for issue in issues
    ]
    data = _graphql(config, f"mutation($project:ID!){{{' '.join(parts)}}}", {"project": snapshot.project_id})
    for issue in issues:
        issue.item_id = data[f"c{issue.number}"]["item"]["id"]


def _move_cards(config: Config, snapshot: Snapshot, issues: list[Issue], today: date) -> None:
    if not issues:
        return
    parts = []
    for issue in issues:
        column = issue.wanted_column(today)
        option = snapshot.options.get(column)
        if option is None:
            raise BoardError(f"the Project has no {column} column")
        parts.append(
            f'm{issue.number}:updateProjectV2ItemFieldValue(input:{{projectId:$project,fieldId:$field,'
            f'itemId:"{issue.item_id}",value:{{singleSelectOptionId:"{option}"}}}}){{projectV2Item{{id}}}}'
        )
        issue.column = column
    _graphql(config, f"mutation($project:ID!,$field:ID!){{{' '.join(parts)}}}", {
        "project": snapshot.project_id, "field": snapshot.field_id,
    })


def _refuse_private(text: str) -> None:
    if reason := private_reason(text):
        raise BoardError(f"text contains {reason}; say where to find it instead")


def create(config: Config, project: str, kind: str, text: str, meta: dict) -> int:
    body = body_of(text, meta)
    _refuse_private(body)
    reply = _call(config, f"repos/{config.board_repo}/issues", {
        "title": title_of(text),
        "body": body,
        "labels": [f"project:{project}", f"kind:{kind}"],
    })
    return reply["number"]


def comment(config: Config, number: int, text: str, note: bool = False) -> None:
    _refuse_private(text)
    _call(config, f"repos/{config.board_repo}/issues/{number}/comments", {
        "body": f"{text}\n\n{NOTE_MARK}" if note else text,
    })


def close(config: Config, number: int) -> None:
    _call(config, f"repos/{config.board_repo}/issues/{number}", {
        "state": "closed", "state_reason": "completed",
    }, "PATCH")


def set_snooze(config: Config, issue: Issue, until: date) -> None:
    meta = {
        "where": issue.where, "since": issue.since, "gate": issue.gate,
        "unblocks": issue.unblocks, "snoozed_until": until.isoformat(),
    }
    _call(config, f"repos/{config.board_repo}/issues/{issue.number}", {
        "body": body_of(issue.text, meta),
    }, "PATCH")


def to_records(issues: list[Issue]) -> list[dict]:
    return [asdict(issue) for issue in issues]


def from_records(records: list[dict]) -> list[Issue]:
    try:
        return [Issue(**record) for record in records]
    except TypeError:
        return []


def updated_at(issue: Issue) -> datetime:
    return datetime.fromisoformat(issue.updated.replace("Z", "+00:00"))
