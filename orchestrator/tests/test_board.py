import hashlib
import json
import os
import stat
from datetime import date

from orchestrator.board import scan
from orchestrator.sessions import SessionsUnknown, parse_agents_output
from support import TempCase, local_noon
from test_markers import WORKLOG
from test_projects import git


def digest(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:4]


class RunnableScanTest(TempCase):
    def test_given_old_worklog_when_scanned_then_markers_show_and_steps_do_not(self):
        self.project("sample")
        path = self.worklogs / "sample.md"
        path.write_text("- [?] decide | anywhere | Keep this visible\n" + WORKLOG, encoding="utf-8")
        stamp = local_noon(date(2026, 10, 1)).timestamp()
        os.utime(path, (stamp, stamp))
        result = scan(self.config())
        self.assertIn("Keep this visible", result.text)
        self.assertNotIn("sample#step-", result.text)
        self.assertNotIn("Fenced question", result.text)

    def test_given_recent_worklog_when_scanned_then_ready_steps_and_backlog_show(self):
        self.project("sample")
        path = self.worklogs / "sample.md"
        path.write_text(WORKLOG, encoding="utf-8")
        stamp = local_noon(date(2026, 10, 25)).timestamp()
        os.utime(path, (stamp, stamp))
        result = scan(self.config())
        self.assertIn("sample#step-B", result.text)
        self.assertIn("sample#step-L", result.text)
        self.assertIn("sample#step-M", result.text)
        self.assertIn("sample#step-I", result.text)
        self.assertNotIn("sample#step-C", result.text)
        self.assertNotIn("sample#step-E", result.text)
        self.assertNotIn("sample#step-F", result.text)
        self.assertNotIn("sample#step-G", result.text)
        self.assertNotIn("sample#step-Z", result.text)
        self.assertNotIn("sample#step-N", result.text)
        self.assertNotIn("Fenced question", result.text)
        self.assertIn("backlog 2", result.text)

    def test_given_mtime_on_the_runnable_boundary_when_scanned_then_that_day_counts(self):
        self.project("sample")
        path = self.worklogs / "sample.md"
        path.write_text("- [ ] B. Go\n", encoding="utf-8")
        included = local_noon(date(2026, 10, 19)).timestamp()
        os.utime(path, (included, included))
        self.assertIn("sample#step-B", scan(self.config()).text)
        excluded = local_noon(date(2026, 10, 18)).timestamp()
        os.utime(path, (excluded, excluded))
        self.assertNotIn("sample#step-B", scan(self.config()).text)

    def test_given_orphan_steps_when_recent_then_they_are_runnable(self):
        path = self.worklogs / "orphan.md"
        path.write_text("- [ ] B. Go\n", encoding="utf-8")
        stamp = local_noon(date(2026, 10, 25)).timestamp()
        os.utime(path, (stamp, stamp))
        result = scan(self.config())
        self.assertIn("orphan#step-B", result.text)
        self.assertEqual(result.orphans, ["orphan"])


class SessionBoardTest(TempCase):
    def dirty_plan(self):
        path = self.project("sample")
        git(path, "init", "-b", "main")
        (path / "note.txt").write_text("synthetic\n", encoding="utf-8")
        plan = path / "docs" / "plans"
        plan.mkdir(parents=True)
        (plan / "README.md").write_text(
            "| # | Phase | Outcome | needs | Status |\n"
            "|---|---|---|---|---|\n"
            "| 1 | Paint | Walls | — | TODO |\n",
            encoding="utf-8",
        )
        return path

    def test_given_busy_session_when_scanned_then_git_and_runnable_hide_and_session_runs(self):
        path = self.dirty_plan()

        def runner():
            return [{"pid": 4, "status": "busy", "cwd": str(path)}]

        result = scan(self.config(agents_runner=runner))
        self.assertFalse(any(item["source"] == "git" for item in result.items))
        self.assertFalse(any(item["section"] == "Runnable" for item in result.items))
        running = [item for item in result.items if item["section"] == "Running"]
        self.assertEqual([item["project"] for item in running], ["sample"])

    def test_given_waiting_session_when_scanned_then_right_now_shows_and_git_stays(self):
        path = self.dirty_plan()

        def runner():
            return [{"pid": 4, "status": "waiting", "waitingFor": "Hold on", "cwd": str(path)}]

        result = scan(self.config(agents_runner=runner))
        self.assertTrue(any(
            item["section"] == "Right now" and item["text"] == "Hold on" for item in result.items
        ))
        self.assertTrue(any(item["id"] == "sample#git-dirty" for item in result.items))
        row = next(item for item in result.items if item["id"] == "sample#row-1")
        self.assertEqual(row["section"], "Runnable")

    def test_given_idle_session_when_scanned_then_git_stays_and_right_now_is_empty(self):
        path = self.dirty_plan()

        def runner():
            return [{"pid": 4, "status": "idle", "cwd": str(path)}]

        result = scan(self.config(agents_runner=runner))
        self.assertFalse(any(item["section"] == "Right now" for item in result.items))
        self.assertTrue(any(item["id"] == "sample#git-dirty" for item in result.items))

    def test_given_shell_session_when_scanned_then_git_stays_and_right_now_is_empty(self):
        path = self.dirty_plan()

        def runner():
            return [{"pid": 4, "status": "shell", "cwd": str(path)}]

        result = scan(self.config(agents_runner=runner))
        self.assertFalse(any(item["section"] == "Right now" for item in result.items))
        self.assertTrue(any(item["id"] == "sample#git-dirty" for item in result.items))

    def test_given_unknown_status_when_scanned_then_it_is_not_busy(self):
        path = self.dirty_plan()

        def runner():
            return [{"pid": 4, "status": "thinking", "cwd": str(path)}]

        result = scan(self.config(agents_runner=runner))
        self.assertTrue(any(item["id"] == "sample#git-dirty" for item in result.items))
        row = next(item for item in result.items if item["id"] == "sample#row-1")
        self.assertEqual(row["section"], "Runnable")

    def test_given_no_git_check_when_dirty_then_git_items_are_skipped(self):
        self.dirty_plan()
        result = scan(self.config(no_git_check=("sample",)))
        self.assertFalse(any(item["source"] == "git" for item in result.items))
        self.assertTrue(any(item["id"] == "sample#row-1" for item in result.items))

    def test_given_failing_agents_when_scanned_then_worklog_items_remain(self):
        self.project("sample")
        (self.worklogs / "sample.md").write_text(
            "- [?] decide | anywhere | Pick one\n", encoding="utf-8"
        )

        def runner():
            raise SessionsUnknown("claude failed")

        result = scan(self.config(agents_runner=runner))
        self.assertIn("Pick one", result.text)
        self.assertIn("live sessions: unknown", result.text)

    def test_given_warning_prefixed_agents_when_scanned_then_waiting_shows(self):
        path = self.project("sample")

        def runner():
            return parse_agents_output("warning: stale\n" + json.dumps([{
                "pid": 4,
                "status": "waiting",
                "waitingFor": "Pick a colour",
                "cwd": str(path),
            }]))

        result = scan(self.config(agents_runner=runner))
        self.assertIn("Pick a colour", result.text)
        self.assertIn("Right now", result.text)


class FailSoftTest(TempCase):
    def test_given_unreadable_worklog_when_scanned_then_other_items_show(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores mode 000")
        self.project("sample")
        good = self.worklogs / "sample.md"
        good.write_text("- [?] decide | anywhere | Visible line\n", encoding="utf-8")
        bad = self.worklogs / "other.md"
        bad.write_text("- [?] decide | anywhere | Hidden line\n", encoding="utf-8")
        bad.chmod(0)
        self.restore_mode(bad)
        result = scan(self.config())
        self.assertIn("Visible line", result.text)
        self.assertNotIn("Hidden line", result.text)

    def test_given_corrupt_state_when_scanned_then_board_still_renders(self):
        self.project("sample")
        (self.worklogs / "sample.md").write_text(
            "- [?] decide | anywhere | Visible line\n", encoding="utf-8"
        )
        cfg = self.config()
        cfg.state_dir.mkdir()
        (cfg.state_dir / "board.json").write_text("{", encoding="utf-8")
        (cfg.state_dir / "board.json").chmod(0o644)
        cfg.status_path.write_text("old\n", encoding="utf-8")
        cfg.status_path.chmod(0o644)
        result = scan(cfg)
        self.assertIn("Visible line", result.text)
        stored = json.loads((cfg.state_dir / "board.json").read_text(encoding="utf-8"))
        self.assertIn("first_seen", stored)
        self.assertEqual(stat.S_IMODE(cfg.state_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((cfg.state_dir / "board.json").stat().st_mode), 0o600)
        self.assertEqual(cfg.status_path.read_text(encoding="utf-8"), result.text)
        self.assertEqual(stat.S_IMODE(cfg.status_path.stat().st_mode), 0o600)

    def test_given_non_repo_project_when_scanned_then_there_is_no_traceback(self):
        self.project("sample")
        (self.worklogs / "sample.md").write_text(
            "- [?] decide | anywhere | Pick one\n", encoding="utf-8"
        )
        result = scan(self.config())
        self.assertIn("Pick one", result.text)
        self.assertFalse(any(item["source"] == "git" for item in result.items))
