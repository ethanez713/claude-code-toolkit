"""An in-memory GitHub that answers the calls orchestrator.issues makes."""

import re

from orchestrator.issues import BoardError, body_of

COLUMNS = ("Decide", "Check", "Next real use", "Over days", "Desk", "Answered", "Snoozed", "Backlog", "Done")
PAGE = 2


class FakeGitHub:
    def __init__(self, private=True, project_public=False):
        self.private = private
        self.project_public = project_public
        self.offline = False
        self.issues = {}
        self.writes = []

    def configure(self, cfg):
        cfg.board_repo, cfg.board_project = "someone/board", 1
        cfg.gh_runner = self.call
        cfg.sleeper = lambda _seconds: None
        return cfg

    def issue(self, project, kind, text, updated="2026-11-02T10:00:00Z", **meta):
        meta = {"where": "anywhere", "since": "2026-11-01", **meta}
        return self._create({
            "title": text, "body": body_of(text, meta), "labels": [f"project:{project}", f"kind:{kind}"],
        }, updated)

    def _create(self, payload, updated="2026-11-02T10:00:00Z"):
        number = len(self.issues) + 1
        self.issues[number] = {
            "title": payload["title"], "body": payload["body"], "labels": payload["labels"],
            "comments": [], "open": True, "updated": updated, "card": False, "column": None,
        }
        return number

    def column(self, number):
        return self.issues[number]["column"]

    def call(self, path, payload, method):
        if self.offline:
            raise BoardError("gh failed: offline")
        if path != "graphql":
            self.writes.append((method, path))
            return self._rest(path, payload, method)
        if payload["query"].lstrip().startswith("mutation"):
            return {"data": self._mutate(payload["query"])}
        return {"data": self._query(payload["variables"])}

    def _rest(self, path, payload, method):
        if path.endswith("/issues"):
            return {"number": self._create(payload)}
        number = int(re.search(r"/issues/(\d+)", path).group(1))
        if path.endswith("/comments"):
            self.issues[number]["comments"].append(payload["body"])
        elif payload.get("state") == "closed":
            self.issues[number]["open"] = False
        else:
            self.issues[number]["body"] = payload["body"]
        return {}

    def _mutate(self, query):
        data = {}
        for alias, node in re.findall(r'(c\d+):addProjectV2ItemById\(.*?contentId:"n(\d+)"', query):
            self.issues[int(node)]["card"] = True
            data[alias] = {"item": {"id": f"i{node}"}}
        for alias, item, option in re.findall(
            r'(m\d+):updateProjectV2ItemFieldValue\(.*?itemId:"i(\d+)".*?OptionId:"([^"]+)"', query
        ):
            self.issues[int(item)]["column"] = option.removeprefix("o-")
            data[alias] = {}
        return data

    def _query(self, variables):
        start = int(variables["cursor"] or 0)
        rows = [(number, row) for number, row in self.issues.items() if row["open"]]
        return {
            "repository": {"isPrivate": self.private, "issues": {
                "pageInfo": {"hasNextPage": start + PAGE < len(rows), "endCursor": str(start + PAGE)},
                "nodes": [self._node(number, row) for number, row in rows[start:start + PAGE]],
            }},
            "user": {"projectV2": {
                "id": "p", "public": self.project_public,
                "field": {"id": "f", "options": [{"id": f"o-{name}", "name": name} for name in COLUMNS]},
            }},
        }

    def _node(self, number, row):
        cards = [{"id": "other", "project": {"id": "elsewhere"}, "fieldValueByName": None}]
        if row["card"]:
            value = {"name": row["column"]} if row["column"] else None
            cards.append({"id": f"i{number}", "project": {"id": "p"}, "fieldValueByName": value})
        return {
            "id": f"n{number}", "number": number, "title": row["title"], "body": row["body"],
            "url": f"https://example.invalid/{number}", "createdAt": "2026-11-02T09:00:00Z",
            "updatedAt": row["updated"], "labels": {"nodes": [{"name": name} for name in row["labels"]]},
            "comments": {"nodes": [{"body": body} for body in row["comments"]]},
            "projectItems": {"nodes": cards},
        }
