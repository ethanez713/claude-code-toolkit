import shutil
from datetime import datetime, timezone

from orchestrator.board import (
    CommandError, add, answer, count_waiting, done, import_worklogs, note, project_view, scan, snooze,
)
from orchestrator.issues import body_of, private_reason, split_body, title_of
from orchestrator.markers import marker_id
from fake_github import FakeGitHub
from support import TempCase
from test_plans import FIXTURE
from test_projects import git


class IssueCase(TempCase):
    def setUp(self):
        super().setUp()
        self.github = FakeGitHub()
        self.cfg = self.github.configure(self.config())
        self.sample = self.project("sample")
        self.worklog = self.worklogs / "sample.md"

    def sections(self, result):
        return {item["id"]: item["section"] for item in result.items}


class BodyTest(TempCase):
    def test_given_metadata_when_written_and_read_then_text_and_fields_survive(self):
        meta = {"where": "phone", "unblocks": "G4 --> next", "gate": None}
        text, read = split_body(body_of("Try <b> it\nUnblocks: nothing", meta))
        self.assertEqual(text, "Try <b> it\nUnblocks: nothing")
        self.assertEqual(read, {"where": "phone", "unblocks": "G4 --> next"})

    def test_given_an_edit_on_the_website_when_read_then_crlf_is_handled(self):
        body = body_of("Pick one", {"where": "desk"}).replace("\n", "\r\n")
        self.assertEqual(split_body(body), ("Pick one", {"where": "desk"}))

    def test_given_a_long_text_when_titled_then_the_hint_goes_and_words_stay_whole(self):
        title = title_of("[Look · 2 min] " + "word " * 40)
        self.assertTrue(title.startswith("word word"))
        self.assertTrue(title.endswith("word…"))
        self.assertLessEqual(len(title), 81)

    def test_given_text_when_screened_then_only_private_details_are_named(self):
        for text in ("at 192.168.0.4", "on 100.101.2.3", "ghp_" + "a" * 30):
            self.assertIsNotNone(private_reason(text), text)
        for text in ("version 10.1.2", "0.115.0", "about 1.10.2.3.4", "task-list"):
            self.assertIsNone(private_reason(text), text)


class BoardTest(IssueCase):
    def test_given_add_when_run_then_the_issue_shows_with_its_number_and_column(self):
        result = add(self.cfg, "sample", "check", "phone", "Look at it", unblocks="4")
        self.assertIn("#1  sample  check  phone  Look at it  0d", result.text)
        self.assertEqual(self.github.column(1), "Check")
        self.assertEqual(result.waiting, 1)
        self.assertFalse(self.worklog.exists())

    def test_given_more_issues_than_a_page_when_scanned_then_all_show(self):
        for index in range(5):
            self.github.issue("sample", "decide", f"Ask {index}")
        self.assertEqual(scan(self.cfg).waiting, 5)

    def test_given_a_comment_from_the_phone_when_scanned_then_the_item_is_answered(self):
        self.github.issue("sample", "decide", "Pick one")
        self.github.issues[1]["comments"].append("the blue\none")
        result = scan(self.cfg)
        self.assertEqual(self.sections(result), {"#1": "Answered, awaiting pick-up"})
        self.assertIn("Pick one → the blue one", result.text)
        self.assertEqual(self.github.column(1), "Answered")

    def test_given_an_agent_note_after_an_answer_when_scanned_then_it_waits_again(self):
        self.github.issue("sample", "decide", "Pick one")
        answer(self.cfg, "1", "blue")
        self.assertEqual(self.sections(note(self.cfg, "#1", "which blue?")), {"#1": "Decide"})
        self.assertIn("→ navy", answer(self.cfg, "1", "navy").text)

    def test_given_done_when_run_then_the_issue_closes(self):
        self.github.issue("sample", "decide", "Pick one")
        self.assertEqual(done(self.cfg, "1").items, [])
        self.assertFalse(self.github.issues[1]["open"])

    def test_given_a_snooze_when_its_day_comes_then_the_item_returns(self):
        self.github.issue("sample", "decide", "Pick one", unblocks="G4")
        hidden = snooze(self.cfg, "1", "1d")
        self.assertEqual((hidden.items, hidden.snoozed, self.github.column(1)), ([], 1, "Snoozed"))
        self.clock["now"] = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(scan(self.cfg).waiting, 1)
        self.assertEqual(self.github.column(1), "Decide")
        self.assertIn("unblocks: G4", project_view(self.cfg, "sample"))

    def test_given_an_answer_on_a_snoozed_item_when_scanned_then_it_shows(self):
        self.github.issue("sample", "decide", "Pick one", snoozed_until="2026-12-01")
        self.github.issues[1]["comments"].append("blue")
        result = scan(self.cfg)
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.snoozed, 0)

    def test_given_backlog_when_scanned_then_it_is_counted_not_listed(self):
        self.github.issue("sample", "backlog", "Old bug")
        result = scan(self.cfg)
        self.assertEqual((result.items, result.backlog, result.waiting), ([], 1, 0))
        self.assertIn("Old bug", project_view(self.cfg, "sample"))

    def test_given_a_plan_gate_when_answered_then_an_issue_replaces_the_row(self):
        readme = self.sample / "docs" / "plans" / "README.md"
        readme.parent.mkdir(parents=True)
        shutil.copy(FIXTURE, readme)
        before = readme.read_bytes()
        result = answer(self.cfg, "sample#G4", "Looks good")
        rows = [item for item in result.items if item["gate"] == "G4"]
        self.assertEqual([row["section"] for row in rows], ["Answered, awaiting pick-up"])
        self.assertEqual(readme.read_bytes(), before)

    def test_given_a_git_item_when_answered_or_done_then_it_is_refused_but_can_be_snoozed(self):
        git(self.sample, "init", "-b", "main")
        (self.sample / "note.txt").write_text("synthetic\n", encoding="utf-8")
        scan(self.cfg)
        for command in (lambda: done(self.cfg, "sample#git-dirty"), lambda: answer(self.cfg, "sample#git-dirty", "ok")):
            with self.assertRaises(CommandError):
                command()
        self.assertEqual(snooze(self.cfg, "sample#git-dirty", "3d").snoozed, 1)

    def test_given_bad_arguments_when_added_or_snoozed_then_nothing_is_written(self):
        self.github.issue("sample", "decide", "Pick one")
        for command in (
            lambda: add(self.cfg, "sample", "nope", "desk", "x"),
            lambda: add(self.cfg, "sample", "desk", "desk", "  "),
            lambda: add(self.cfg, "sample", "desk", "desk", "router at 192.168.0.1"),
            lambda: answer(self.cfg, "1", "it is ghp_" + "a" * 30),
            lambda: snooze(self.cfg, "1", "soon"),
            lambda: done(self.cfg, "99"),
        ):
            with self.assertRaises(CommandError):
                command()
        self.assertEqual(self.github.writes, [])


class PrivacyTest(IssueCase):
    def test_given_a_public_repo_or_project_when_written_to_then_it_is_refused(self):
        for github in (FakeGitHub(private=False), FakeGitHub(project_public=True)):
            github.issue("sample", "decide", "Pick one")
            cfg = github.configure(self.config())
            self.worklog.write_text("- [?] decide | anywhere | Left here\n", encoding="utf-8")
            for command in (
                lambda: add(cfg, "sample", "decide", "desk", "secret plan"),
                lambda: answer(cfg, "1", "yes"),
                lambda: note(cfg, "1", "hm"),
                lambda: snooze(cfg, "1", "2d"),
                lambda: import_worklogs(cfg),
            ):
                with self.assertRaises(CommandError) as caught:
                    command()
                self.assertIn("public", str(caught.exception))
            self.assertEqual(github.writes, [])


class OfflineTest(IssueCase):
    def test_given_no_network_when_scanned_then_the_last_copy_shows_and_writes_fail(self):
        self.github.issue("sample", "decide", "Pick one")
        scan(self.cfg)
        self.github.offline = True
        result = scan(self.cfg)
        self.assertEqual(result.waiting, 1)
        self.assertIn("showing the last copy", result.text)
        self.clock["now"] = datetime(2026, 11, 2, 13, 0, tzinfo=timezone.utc)
        self.assertEqual(count_waiting(self.cfg), 1)
        with self.assertRaises(CommandError):
            answer(self.cfg, "1", "yes")


class ImportTest(IssueCase):
    LINES = (
        "keep me  \n"
        "- [?] check | phone | Try it | unblocks: 4 | since: 2026-10-01\n"
        "- [a] decide | anywhere | Pick one | answer: blue | answered: 2026-10-20\n"
        "- [?] decide | desk | Router at 192.168.0.1\n"
        "- [?] not split\n"
        "- [ ] 1. Ready step\n"
        "## Findings\n"
        "- [ ] Old bug\n"
        "- [x] Fixed bug\n"
    )

    def test_given_leftovers_when_imported_then_each_moves_once_and_unsafe_ones_stay(self):
        self.worklog.write_text(self.LINES, encoding="utf-8")
        scan(self.cfg)
        snooze(self.cfg, marker_id("sample", "Try it"), "2026-12-01")
        self.assertIn("would move", import_worklogs(self.cfg, dry_run=True))
        self.assertEqual(self.github.writes, [])
        report = import_worklogs(self.cfg)
        self.assertEqual(
            self.worklog.read_text(encoding="utf-8"),
            "keep me  \n- [?] decide | desk | Router at 192.168.0.1\n- [?] not split\n"
            "- [ ] 1. Ready step\n## Findings\n- [x] Fixed bug\n",
        )
        self.assertIn("private network address", report)
        self.assertIn("malformed", report)
        scan(self.cfg)
        self.assertEqual([self.github.column(n) for n in (1, 2, 3)], ["Snoozed", "Answered", "Backlog"])
        self.assertIn("since", self.github.issues[1]["body"])
        self.assertIn("2026-10-01", self.github.issues[1]["body"])

    def test_given_an_import_cut_off_before_the_answer_when_rerun_then_nothing_doubles_or_is_lost(self):
        self.github.issue("sample", "decide", "Pick one")
        self.worklog.write_text("- [a] decide | anywhere | Pick one | answer: blue\n", encoding="utf-8")
        import_worklogs(self.cfg)
        self.assertEqual(len(self.github.issues), 1)
        self.assertEqual(self.github.issues[1]["comments"], ["blue"])
        self.assertEqual(self.worklog.read_text(encoding="utf-8"), "")

    def test_given_a_leftover_line_when_answered_then_import_is_named(self):
        self.worklog.write_text("- [?] decide | anywhere | Pick one\n", encoding="utf-8")
        scan(self.cfg)
        with self.assertRaises(CommandError) as caught:
            answer(self.cfg, marker_id("sample", "Pick one"), "blue")
        self.assertIn("orch import", str(caught.exception))
