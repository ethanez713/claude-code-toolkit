import json
import shutil
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from orchestrator import store
from orchestrator.api import handle
from orchestrator.board import (
    CommandError, add, answer, done, import_worklogs, note, project_view, scan, snooze,
)
from orchestrator.effort import effort_of
from orchestrator.markers import marker_id
from orchestrator.sessions import SessionsUnknown
from support import TempCase
from test_plans import FIXTURE
from test_projects import git


class StoreCase(TempCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.config()
        self.sample = self.project("sample")
        self.worklog = self.worklogs / "sample.md"

    def item(self, text="Pick one", kind="decide", **fields):
        return store.create(self.cfg, "sample", kind, text, **fields).number

    def sections(self, result):
        return {item["id"]: item["section"] for item in result.items}

    def api(self, op, ref="", **fields):
        return handle(self.cfg, {"op": op, "ref": ref, **fields})

    def plan(self):
        readme = self.sample / "docs" / "plans" / "README.md"
        readme.parent.mkdir(parents=True)
        shutil.copy(FIXTURE, readme)
        return readme


class BoardTest(StoreCase):
    def test_given_add_when_run_then_the_item_shows_with_its_number(self):
        result = add(self.cfg, "sample", "check", "phone", "Look at it", unblocks="4")
        self.assertIn("#1  sample  check  phone  Look at it  0d", result.text)
        self.assertEqual(result.waiting, 1)
        self.assertFalse(self.worklog.exists())

    def test_given_an_agent_note_after_an_answer_when_scanned_then_it_waits_again(self):
        self.item()
        self.assertEqual(self.sections(answer(self.cfg, "1", "blue")), {"#1": "Answered, awaiting pick-up"})
        self.assertEqual(self.sections(note(self.cfg, "#1", "which blue?")), {"#1": "Decide"})
        self.assertIn("Pick one → navy", answer(self.cfg, "1", "navy").text)

    def test_given_done_when_run_then_the_item_leaves_and_its_number_is_not_reused(self):
        self.item()
        self.assertEqual(done(self.cfg, "1").items, [])
        self.assertEqual(self.item(), 2)

    def test_given_a_snooze_when_its_day_comes_then_the_item_returns(self):
        self.item(unblocks="G4")
        hidden = snooze(self.cfg, "1", "1d")
        self.assertEqual((hidden.items, hidden.snoozed), ([], 1))
        self.clock["now"] = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(scan(self.cfg).waiting, 1)
        self.assertIn("unblocks: G4", project_view(self.cfg, "sample"))

    def test_given_an_answer_on_a_snoozed_item_when_scanned_then_it_shows(self):
        self.item(snoozed_until="2026-12-01")
        result = answer(self.cfg, "1", "blue")
        self.assertEqual((len(result.items), result.snoozed), (1, 0))

    def test_given_backlog_when_scanned_then_it_is_counted_not_listed(self):
        self.item("Old bug", "backlog")
        result = scan(self.cfg)
        self.assertEqual((result.items, result.backlog, result.waiting), ([], 1, 0))
        self.assertIn("Old bug", project_view(self.cfg, "sample"))
        self.assertEqual(self.sections(answer(self.cfg, "1", "fix it")), {"#1": "Answered, awaiting pick-up"})

    def test_given_a_plan_gate_when_answered_then_one_item_replaces_the_row(self):
        readme = self.plan()
        before = readme.read_bytes()
        scan(self.cfg)
        self.api("answer", "sample#G4", text="Looks good")
        result = answer(self.cfg, "sample#G4", "Really")
        rows = [item for item in result.items if item["gate"] == "G4"]
        self.assertEqual([row["section"] for row in rows], ["Answered, awaiting pick-up"])
        self.assertIn("Looks good / Really", result.text)
        self.assertEqual(readme.read_bytes(), before)

    def test_given_a_plan_gate_when_closed_then_it_is_refused(self):
        self.plan()
        scan(self.cfg)
        with self.assertRaises(CommandError):
            done(self.cfg, "sample#G4")
        self.assertEqual(store.open_items(self.cfg), [])

    def test_given_a_git_item_when_answered_or_done_then_it_is_refused_but_can_be_snoozed(self):
        git(self.sample, "init", "-b", "main")
        (self.sample / "note.txt").write_text("synthetic\n", encoding="utf-8")
        scan(self.cfg)
        for command in (lambda: done(self.cfg, "sample#git-dirty"), lambda: answer(self.cfg, "sample#git-dirty", "ok")):
            with self.assertRaises(CommandError):
                command()
        self.assertEqual(snooze(self.cfg, "sample#git-dirty", "3d").snoozed, 1)

    def test_given_bad_arguments_when_run_then_nothing_is_written(self):
        self.item()
        before = self.cfg.store_path.read_bytes()
        key = "ghp_" + "a" * 30
        for command in (
            lambda: add(self.cfg, "sample", "nope", "desk", "x"),
            lambda: add(self.cfg, "sample", "desk", "desk", "  "),
            lambda: add(self.cfg, "sample", "decide", "desk", "x", options=[key]),
            lambda: answer(self.cfg, "1", f"it is {key}"),
            lambda: snooze(self.cfg, "1", "soon"),
            lambda: done(self.cfg, "99"),
        ):
            with self.assertRaises(CommandError):
                command()
        self.assertEqual(self.cfg.store_path.read_bytes(), before)


class FileTest(StoreCase):
    def test_given_sessions_writing_at_once_when_done_then_every_item_is_kept(self):
        with ThreadPoolExecutor(8) as pool:
            numbers = list(pool.map(lambda index: self.item(f"Ask {index}"), range(24)))
        self.assertEqual(sorted(numbers), list(range(1, 25)))
        self.assertEqual(len(store.open_items(self.cfg)), 24)

    def test_given_a_damaged_file_when_used_then_it_is_refused_and_left_alone(self):
        self.item()
        self.cfg.store_path.write_text("{", encoding="utf-8")
        for command in (lambda: scan(self.cfg), lambda: self.item()):
            with self.assertRaises(CommandError):
                command()
        self.assertEqual(self.cfg.store_path.read_text(encoding="utf-8"), "{")

    def test_given_many_days_when_written_then_recent_copies_are_kept_private(self):
        for _ in range(store.DAILY_COPIES + 4):
            self.item()
            self.clock["now"] += timedelta(days=1)
        copies = sorted((self.cfg.store_path.parent / "daily").glob("*.json"))
        self.assertEqual(len(copies), store.DAILY_COPIES)
        for path in (self.cfg.store_path, copies[0]):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.cfg.store_path.parent.stat().st_mode), 0o700)


class ApiTest(StoreCase):
    def test_given_every_kind_of_item_when_listed_then_each_has_a_state(self):
        self.item()
        self.item("Old bug", "backlog")
        self.item("Later", snoozed_until="2026-12-01")
        self.item("Said")
        self.api("answer", "#4", text="yes")
        self.plan()
        rows = {row["ref"]: row for row in json.loads(json.dumps(self.api("board")))["items"]}
        self.assertEqual([rows[f"#{n}"]["state"] for n in (1, 2, 3, 4)], ["waiting", "backlog", "snoozed", "answered"])
        self.assertEqual((rows["sample#G4"]["state"], rows["sample#G4"]["source"]), ("waiting", "gate"))

    def test_given_a_mistake_when_undone_then_the_item_is_as_before(self):
        self.item()
        self.api("answer", "#1", text="yes")
        self.assertEqual(self.api("retract", "#1")["item"]["state"], "waiting")
        self.assertEqual(self.api("drop", "#1")["item"]["state"], "closed")
        self.assertEqual(self.api("reopen", "#1")["item"]["state"], "waiting")
        self.assertEqual(self.api("snooze", "#1", until="3d")["item"]["state"], "snoozed")
        self.assertEqual(self.api("snooze", "#1")["item"]["state"], "waiting")

    def test_given_an_agent_has_replied_when_retracted_then_it_is_refused(self):
        self.item()
        self.api("answer", "#1", text="yes")
        note(self.cfg, "1", "done, and then?")
        with self.assertRaises(CommandError):
            self.api("retract", "#1")

    def test_given_a_question_when_an_agent_replies_then_the_item_waits_again(self):
        self.item()
        self.assertTrue(self.api("ask", "#1", text="What is this?")["item"]["asks"])
        self.assertIn("question: What is this?", project_view(self.cfg, "sample"))
        note(self.cfg, "1", "The colour of the icon")
        row = self.api("board")["items"][0]
        self.assertEqual((row["state"], row["asks"], len(row["thread"])), ("waiting", False, 2))


class PlaceTest(StoreCase):
    def test_given_a_session_open_in_the_project_when_placed_then_it_is_named(self):
        self.project("other")
        self.cfg.agents_runner = lambda: [
            {"cwd": str(self.sample / "src"), "name": "Widget fixes", "status": "idle"},
            {"cwd": str(self.tmp / "projects" / "other"), "name": "Else", "status": "busy"},
        ]
        place = self.api("place", project="sample")
        self.assertEqual((place["path"], place["git"]), (str(self.sample.resolve()), False))
        self.assertEqual(place["live"], ["Widget fixes (idle)"])

    def test_given_no_folder_or_an_unknown_session_list_when_placed_then_it_is_refused(self):
        with self.assertRaises(CommandError):
            self.api("place", project="phone-battery")

        def broken():
            raise SessionsUnknown("no list")

        self.cfg.agents_runner = broken
        with self.assertRaises(CommandError):
            self.api("place", project="sample")


class EffortTest(TempCase):
    def test_given_kind_place_and_tag_when_read_then_the_group_says_where_it_can_be_done(self):
        for kind, where, text, group, minutes in (
            ("decide", "anywhere", "[Yes/no · 1 min] Drop it?", "answer", 1),
            ("decide", "desk", "[Fact, then choice · 3 min] Which?", "know", 3),
            ("check", "both phones", "[Try on phones · 45 min] All", "phone", 45),
            ("check", "phone", "[Try on phone · 10 min, then 1 h] Limit", "phone", 10),
            ("desk", "server", "Restart it", "desk", None),
            ("event", "phone", "[Real use] Next shop", "later", None),
        ):
            effort = effort_of(kind, where, text)
            self.assertEqual((effort.group, effort.minutes), (group, minutes), text)
            self.assertFalse(effort.body.startswith("["))

    def test_given_a_choice_in_prose_when_read_then_its_options_become_buttons(self):
        effort = effort_of("decide", "anywhere", "Which first? 1) Router: fixed addresses. 2) None. Recommend yes: quick")
        self.assertEqual((effort.options, effort.recommend), (["Router", "None"], "Yes"))

    def test_given_steps_or_a_conditional_pick_when_read_then_nothing_is_offered(self):
        self.assertEqual(effort_of("check", "phone", "1) open it 2) close it").options, [])
        self.assertIsNone(effort_of("decide", "desk", "Recommend the router if you want fewer drops").recommend)

    def test_given_explicit_fields_when_read_then_they_win_over_the_prose(self):
        effort = effort_of("decide", "desk", "1) a 2) b. Recommend no", "B", ["A", "B"])
        self.assertEqual((effort.options, effort.recommend), (["A", "B"], "B"))


class ImportTest(StoreCase):
    LINES = (
        "keep me  \n"
        "- [?] check | phone | Try it | unblocks: 4 | since: 2026-10-01\n"
        "- [a] decide | anywhere | Pick one | answer: blue | answered: 2026-10-20\n"
        f"- [?] decide | desk | Use ghp_{'a' * 30}\n"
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
        self.assertEqual(store.open_items(self.cfg), [])
        report = import_worklogs(self.cfg)
        self.assertEqual(
            self.worklog.read_text(encoding="utf-8"),
            f"keep me  \n- [?] decide | desk | Use ghp_{'a' * 30}\n- [?] not split\n"
            "- [ ] 1. Ready step\n## Findings\n- [x] Fixed bug\n",
        )
        self.assertIn("key or token", report)
        self.assertIn("malformed", report)
        items = store.open_items(self.cfg)
        self.assertEqual([item.column(self.cfg.today()) for item in items], ["Snoozed", "Answered", "Backlog"])
        self.assertEqual(items[0].since, "2026-10-01")

    def test_given_an_import_cut_off_before_the_answer_when_rerun_then_nothing_doubles_or_is_lost(self):
        self.item()
        self.worklog.write_text("- [a] decide | anywhere | Pick one | answer: blue\n", encoding="utf-8")
        import_worklogs(self.cfg)
        self.assertEqual([item.answer for item in store.open_items(self.cfg)], ["blue"])
        self.assertEqual(self.worklog.read_text(encoding="utf-8"), "")

    def test_given_a_leftover_line_when_answered_then_import_is_named(self):
        self.worklog.write_text("- [?] decide | anywhere | Pick one\n", encoding="utf-8")
        scan(self.cfg)
        with self.assertRaises(CommandError) as caught:
            answer(self.cfg, marker_id("sample", "Pick one"), "blue")
        self.assertIn("orch import", str(caught.exception))
