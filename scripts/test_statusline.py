"""Rendered status line and persisted rate-limit state, through the stdin contract."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "statusline.py"
ANSI = re.compile(r"\x1b\[\d+m")
FULL = {
    "model": {"id": "claude-opus-4-8-20260101", "display_name": "Opus"},
    "effort": {"level": "high"},
    "thinking": {"enabled": True},
    "context_window": {"used_percentage": 8.4},
    "rate_limits": {
        "five_hour": {"used_percentage": 24, "resets_at": 1_800_000_000},
        "seven_day": {"used_percentage": 37, "resets_at": 1_800_400_000},
    },
    "workspace": {"current_dir": "/work/garden/"},
}


class StatusLineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "autoresume" / "state.json"

    def render(self, payload):
        env = {**os.environ, "CCAR_STATE_JSON": str(self.state), "TZ": "UTC"}
        proc = subprocess.run([sys.executable, str(SCRIPT)], input=payload, env=env,
                              capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        return proc.stdout

    def render_plain(self, payload):
        return ANSI.sub("", self.render(payload))

    def test_given_a_full_payload_when_rendered_then_every_section_shows(self):
        self.assertEqual(
            self.render_plain(json.dumps(FULL)),
            "Opus 4.8 hi · ctx 8% · 5h 24%, resets 08:00 · 7d 37% · garden\n")

    def test_given_null_blocks_when_rendered_then_the_line_still_shows(self):
        payload = dict.fromkeys(FULL)
        self.assertEqual(self.render(json.dumps(payload)), "Claude no thinking · ctx 0%\n")

    def test_given_usage_when_rendered_then_only_high_values_are_coloured(self):
        for used, shown in ((74, "ctx 74% "), (75, "ctx \033[33m75%\033[0m "),
                            (89, "ctx \033[33m89%\033[0m "), (90, "ctx \033[31m90%\033[0m ")):
            with self.subTest(used=used):
                payload = {**FULL, "context_window": {"used_percentage": used}}
                self.assertIn(shown, self.render(json.dumps(payload)))

    def test_given_a_payload_that_is_not_an_object_when_rendered_then_the_line_is_blank(self):
        for payload in ("", "not-json{", "[]", "null"):
            with self.subTest(payload=payload):
                self.assertEqual(self.render(payload), "\n")

    def test_given_rate_limits_when_rendered_then_they_are_saved_privately(self):
        self.render(json.dumps(FULL))
        saved = json.loads(self.state.read_text())
        self.assertIsInstance(saved.pop("captured_at"), int)
        self.assertEqual(saved, {"resets_at": 1_800_000_000, "used_percentage": 24, "seven_day": {
            "resets_at": 1_800_400_000, "used_percentage": 37}})
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o600)
        self.assertEqual(os.listdir(self.state.parent), ["state.json"])

    def test_given_no_rate_limits_when_rendered_then_the_saved_state_is_kept(self):
        self.render(json.dumps(FULL))
        before = self.state.read_bytes()
        self.render(json.dumps({**FULL, "rate_limits": None}))
        self.assertEqual(self.state.read_bytes(), before)

    def test_given_another_render_mid_write_when_rendered_then_its_temp_file_is_left_alone(self):
        self.state.parent.mkdir()
        other = self.state.with_name("state.json.tmp")
        other.write_text("half")
        self.render(json.dumps(FULL))
        self.assertEqual(other.read_text(), "half")


if __name__ == "__main__":
    unittest.main()
