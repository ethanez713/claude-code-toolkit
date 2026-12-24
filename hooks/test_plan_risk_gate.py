"""Which plans the ExitPlanMode gate accepts, through its stdin and exit-code contract."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import plan_risk_gate as gate


class PlanRiskGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, value in (("PLANS", self.tmp / "plans"), ("LOG", self.tmp / "logs" / "gate.jsonl")):
            patcher = mock.patch.object(gate, name, str(value))
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_hook(self, payload):
        err = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(payload)), redirect_stderr(err):
            code = gate.main()
        return code, err.getvalue()

    def submit(self, plan):
        return self.run_hook(json.dumps({"tool_input": {"plan": plan}}))

    def test_given_a_plan_that_opens_with_a_risk_block_when_submitted_then_it_passes(self):
        for plan in (
            "Risk: routine. Docs only.\n\nSteps",
            "**Risk:** routine. Docs only.",
            "# Title\n\nRisk: routine. Docs only.",
            "## ⚠ Critical decisions\n- Drop the table",
            "# Title\n\n## Critical decisions\n- Drop the table",
            "# ⚠ Critical decisions\n- Drop the table",
        ):
            with self.subTest(plan=plan):
                self.assertEqual(self.submit(plan), (0, ""))

    def test_given_a_plan_without_a_leading_risk_block_when_submitted_then_it_is_rejected(self):
        for plan in (
            "# Title\n\nSteps first\n\nRisk: routine. Too late.",
            "Risk: high. Drops a table.",
            "# Only a title",
        ):
            with self.subTest(plan=plan):
                self.assertEqual(self.submit(plan), (2, gate.REJECTION))

    def test_given_only_a_plan_file_when_submitted_then_the_file_is_judged(self):
        plan = self.tmp / "plan.md"
        plan.write_text("No block here", encoding="utf-8")
        payload = json.dumps({"tool_input": {"planFilePath": str(plan)}})
        self.assertEqual(self.run_hook(payload)[0], 2)

    def test_given_no_readable_plan_when_submitted_then_the_session_is_not_trapped(self):
        for payload in ("", "not-json{", "[]", "{}", '{"tool_input": {"plan": "  "}}'):
            with self.subTest(payload=payload):
                self.assertEqual(self.run_hook(payload), (0, ""))


if __name__ == "__main__":
    unittest.main()
