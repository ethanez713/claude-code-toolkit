"""Hermetic tests for drift.py: HOME and the registry are temp directories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

DRIFT = Path(__file__).with_name("drift.py")


class DriftTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.registry = self.home / "external-truth.json"

    def register(self, last_verified, triggers=()):
        self.registry.write_text(json.dumps({"known_models": ["claude-old-1"], "entries": [{
            "id": "prices", "claim": "a price", "files": ["prices.json"], "sources": ["the docs"],
            "verify": "compare", "cadence_days": 30, "triggers": list(triggers),
            "last_verified": last_verified,
        }]}))

    def write_transcript(self, model):
        project = self.home / ".claude" / "projects" / "garden"
        project.mkdir(parents=True)
        (project / "s.jsonl").write_text(json.dumps(
            {"message": {"model": model}}, separators=(",", ":")) + "\n")

    def drift(self, *args):
        return subprocess.run(
            [sys.executable, str(DRIFT), *args], capture_output=True, text=True,
            env=os.environ | {"HOME": str(self.home), "DRIFT_REGISTRY": str(self.registry)})

    def test_given_an_entry_past_its_cadence_when_due_then_it_is_listed(self):
        self.register((date.today() - timedelta(days=30)).isoformat())
        self.assertIn("[prices] cadence: 30d", self.drift("due").stdout)

    def test_given_an_entry_within_its_cadence_when_due_then_nothing_is(self):
        self.register((date.today() - timedelta(days=29)).isoformat())
        self.assertEqual(self.drift("due").stdout, "nothing due\n")

    def test_given_a_new_model_when_due_then_the_trigger_fires_until_it_is_learned(self):
        self.register(date.today().isoformat(), triggers=["new-model"])
        self.write_transcript("claude-new-2")
        self.assertIn("[prices] trigger new-model: claude-new-2", self.drift("due").stdout)
        self.drift("models", "--learn")
        self.assertEqual(self.drift("due").stdout, "nothing due\n")

    def test_given_an_entry_when_verified_then_it_is_stamped_and_logged(self):
        self.register("2026-01-01")
        self.assertEqual(self.drift("verified", "prices", "--note", "unchanged").returncode, 0)
        entry = json.loads(self.registry.read_text())["entries"][0]
        self.assertEqual(entry["last_verified"], date.today().isoformat())
        logged = json.loads((self.home / "drift.jsonl").read_text())
        self.assertEqual((logged["previous"], logged["note"]), ("2026-01-01", "unchanged"))

    def test_given_no_registry_when_due_then_the_missing_path_is_named(self):
        proc = self.drift("due")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, f"no registry at {self.registry}\n")


if __name__ == "__main__":
    unittest.main()
