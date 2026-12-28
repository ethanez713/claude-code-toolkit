import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from turn_gate import HOME, is_heavy, is_read_only, refusal, slug

HEAVY = [
    "./gradlew assembleDebug",
    "flock ~/.claude/worklog/gradle.lock ./gradlew --no-daemon --max-workers=4 lintDebug",
    "cd ~/app && LANG=C timeout 600 ./gradlew test 2>&1 | tail -20",
    "app/gradlew -p app :core:test",
    "pyrun pytest -q tests/",
    "./venv/bin/python -m pytest -q -p no:cacheprovider",
    "for i in 1 2; do pytest -q; done",
    "nohup bash -c 'cd app && ./gradlew test' > log &",
    "npm run build",
]
LIGHT = [
    "turn run -- ./gradlew assembleDebug",
    "cd app && turn run -- bash -c 'cd app && ./gradlew test && pytest -q'",
    "grep -rn gradlew README.md",
    "git commit -m 'Run pytest and gradlew in CI'",
    "cat gradle.properties app/build.gradle.kts",
    "cat > ci.sh <<'EOF'\n./gradlew test\nEOF",
    "ls ~/.cache/ms-playwright",
]


def rota(holder):
    return {"holder": holder, "since": 0, "order": ["beta_app"], "waiting": {}, "done": {"old": "x"}}


class Commands(unittest.TestCase):
    def test_given_a_build_test_or_browser_when_checked_then_it_is_heavy(self):
        for command in HEAVY:
            with self.subTest(command):
                self.assertTrue(is_heavy(command))

    def test_given_a_wrapped_or_merely_mentioned_job_when_checked_then_it_is_light(self):
        for command in LIGHT:
            with self.subTest(command):
                self.assertFalse(is_heavy(command))

    def test_given_reading_then_running_when_checked_then_it_is_not_read_only(self):
        self.assertTrue(is_read_only("cd x && git status --short | head -5; grep run log 2>&1"))
        self.assertFalse(is_read_only("git status; adb install app.apk"))
        self.assertFalse(is_read_only("turn run -- true"))


class Refusals(unittest.TestCase):
    def test_given_no_rota_when_anything_runs_then_it_is_allowed(self):
        self.assertIsNone(refusal(None, slug(HOME / "beta_app"), "./gradlew test"))

    def test_given_another_holder_when_a_waiting_project_touches_the_phone_then_it_is_refused(self):
        self.assertIn("not beta_app's turn", refusal(rota("alpha"), slug(HOME / "beta_app"), "adb shell input tap 1 1"))

    def test_given_nobody_holds_when_a_waiting_project_builds_then_it_is_refused(self):
        self.assertIn("nobody yet", refusal(rota(None), slug(HOME / "beta_app"), "turn run -- ./gradlew test"))

    def test_given_a_finished_project_when_it_wakes_by_itself_then_it_is_refused(self):
        self.assertIsNotNone(refusal(rota("alpha"), slug(HOME / "old"), "bash gallery.sh"))

    def test_given_the_holder_when_it_builds_unwrapped_then_it_is_told_to_wrap(self):
        self.assertIn("turn run --", refusal(rota("alpha"), slug(HOME / "alpha"), "./gradlew test"))

    def test_given_a_project_outside_the_rota_when_it_works_lightly_then_it_is_allowed(self):
        self.assertIsNone(refusal(rota("alpha"), slug(HOME / "elsewhere"), "python3 notes.py"))


class Cli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def turn(self, *args, need_mb="1", **extra):
        env = {**os.environ, "TURN_DIR": f"{self.dir.name}/turn", "TURN_NEED_MB": need_mb, **extra}
        return subprocess.run([sys.executable, str(Path(__file__).with_name("turn_gate.py")), *args],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_given_two_jobs_when_run_together_then_they_do_not_overlap(self):
        log = Path(self.dir.name) / "log"
        job = f"echo start >> {log}; sleep 0.6; echo end >> {log}"
        command = [sys.executable, str(Path(__file__).with_name("turn_gate.py")), "run", "--", "bash", "-c", job]
        env = {**os.environ, "TURN_DIR": f"{self.dir.name}/turn", "TURN_NEED_MB": "1"}
        first, second = subprocess.Popen(command, env=env), subprocess.Popen(command, env=env)
        self.assertEqual((first.wait(30), second.wait(30)), (0, 0))
        self.assertEqual(log.read_text().split(), ["start", "end", "start", "end"])

    def test_given_a_failing_job_when_run_then_its_exit_code_is_kept(self):
        self.assertEqual(self.turn("run", "--", "bash", "-c", "exit 3").returncode, 3)

    def test_given_a_job_inside_a_job_when_run_then_it_does_not_deadlock(self):
        inner = f"{sys.executable} {Path(__file__).with_name('turn_gate.py')} run -- true"
        self.assertEqual(self.turn("run", "--", "bash", "-c", inner).returncode, 0)

    def test_given_a_rota_when_a_non_holder_releases_then_nothing_changes(self):
        self.turn("start", "alpha", "beta")
        self.assertEqual(self.turn("done", "beta", "x").returncode, 1)
        self.assertEqual(json.loads((Path(self.dir.name) / "turn/state.json").read_text())["order"], ["alpha", "beta"])

    def test_given_a_held_turn_when_given_to_another_then_it_is_refused(self):
        self.turn("start", "alpha", "beta")
        self.assertEqual(self.turn("give", "alpha").returncode, 0)
        self.assertEqual(self.turn("give", "beta").returncode, 1)

    def test_given_an_open_rota_when_started_again_then_it_is_refused(self):
        self.turn("start", "alpha")
        self.assertEqual(self.turn("start", "beta").returncode, 1)


if __name__ == "__main__":
    unittest.main()
