"""Path matching, gate behaviour and stdin contract for write_tests_hook.py."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import write_tests_hook as hook


def event(tool, path, path_key="file_path", session="s1", transcript=""):
    return {"tool_name": tool, "tool_input": {path_key: path}, "session_id": session,
            "transcript_path": transcript}


class PathTest(unittest.TestCase):
    def test_given_test_file_paths_when_matched_then_each_is_a_test(self):
        for path in (
            "app/src/test/java/FooTest.kt",
            "test_parser.py",
            "parser_test.py",
            "tests/conftest.py",
            "src/test/java/com/foo/Helper.kt",
            "app/src/androidTest/java/Launch.kt",
            r"app\src\test\java\Foo.kt",
        ):
            with self.subTest(path=path):
                self.assertTrue(hook.is_test_path(path))

    def test_given_production_paths_when_matched_then_none_is_a_test(self):
        for path in ("app/src/main/java/Foo.kt", "latest.py", "Contest.kt", "testing/foo.py", ""):
            with self.subTest(path=path):
                self.assertFalse(hook.is_test_path(path))

    def test_given_a_read_of_a_test_file_when_checked_then_it_is_not_a_test_write(self):
        self.assertFalse(hook.is_test_write(event("Read", "FooTest.kt")))

    def test_given_no_path_when_checked_then_it_is_not_a_test_write(self):
        self.assertFalse(hook.is_test_write({"tool_name": "Write", "tool_input": {}}))

    def test_given_the_path_key_when_checked_then_it_is_read_like_file_path(self):
        self.assertTrue(hook.is_test_write(event("Write", "foo_test.py", path_key="path")))


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.log = self.tmp / "logs" / "gate.jsonl"
        for name, value in (("MARKERS", self.tmp / "markers"), ("LOG", self.log)):
            patcher = mock.patch.object(hook, name, str(value))
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_hook(self, payload):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(payload)), redirect_stdout(out):
            self.assertEqual(hook.main(), 0)
        return out.getvalue()

    def send(self, *args, **kwargs):
        return self.run_hook(json.dumps(event(*args, **kwargs)))

    def test_given_no_log_directory_when_the_first_test_is_written_then_it_is_denied(self):
        output = json.loads(self.send("Write", "FooTest.kt"))["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual(output["permissionDecisionReason"], hook.GATE_REASON)

    def test_given_an_unwritable_log_when_the_first_test_is_written_then_it_is_still_denied(self):
        self.log.parent.write_text("a file where the directory should be")
        self.assertIn('"deny"', self.send("Write", "FooTest.kt"))

    def test_given_a_production_file_when_written_then_the_hook_is_silent(self):
        self.assertEqual(self.send("Write", "src/main/Foo.kt"), "")

    def test_given_a_gated_session_when_it_writes_again_then_only_new_sessions_are_denied(self):
        self.send("Write", "FooTest.kt", session="one")
        self.assertEqual(self.send("Edit", "tests/test_x.py", session="one"), "")
        self.assertIn('"deny"', self.send("Write", "BarTest.kt", session="two"))

    def test_given_the_skill_was_already_invoked_when_a_test_is_written_then_it_passes(self):
        transcript = self.tmp / "t.jsonl"
        transcript.write_text(json.dumps({"message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "write-tests"}}]}}) + "\n")
        self.assertEqual(self.send("Write", "FooTest.kt", transcript=str(transcript)), "")
        self.assertTrue(json.loads(self.log.read_text())["already_invoked"])

    def test_given_unusable_input_when_run_then_the_hook_is_silent(self):
        for payload in ("", "not-json{", "[]", json.dumps(event("Write", "FooTest.kt", session=""))):
            with self.subTest(payload=payload):
                self.assertEqual(self.run_hook(payload), "")


if __name__ == "__main__":
    unittest.main()
