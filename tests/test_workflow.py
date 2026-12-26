"""End-to-end workflow tests against the in-memory FakeMeko (no network)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)
TESTS = os.path.dirname(os.path.abspath(__file__))
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)

from fakemeko import FakeMeko  # noqa: E402
from sightline.digest import record_digest  # noqa: E402
from sightline.explain import compile_record  # noqa: E402
from sightline.replay import replay_record  # noqa: E402
from sightline.workflow import Workflow  # noqa: E402


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.fk = FakeMeko()
        self.tmp = tempfile.TemporaryDirectory()
        self.w = Workflow(self.fk, datapack_id="dp-test", state_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _compile(self, cid):
        conv = self.fk.call_tool("conversation_get", {
            "conversation_id": cid, "agent_id": "sightline:orchestrator",
            "include_messages": True, "limit": 200, "datapack_id": "dp-test"})["data"]
        return compile_record(conv, langfuse_project_id="proj-test")

    def test_allowed_decision_and_ledger(self):
        out = self.w.run("PR-1041")
        self.assertEqual(out["outcome"], "ALLOWED")
        self.assertEqual(out["approved_amount_usd"], 4890)
        self.assertEqual(self.w.ledger.row("D-110")["remaining"], 99610)
        rec = self._compile(out["conversation_id"])
        self.assertEqual(rec["outcome"], "ALLOWED")
        self.assertEqual(len(rec["trail"]), 6)
        self.assertEqual(record_digest(rec), rec["digest"])
        self.assertTrue(replay_record(rec)["match"])
        # every check cites at least one evidence item that exists
        refs = {e["ref"] for e in rec["evidence"]}
        for c in rec["checks"]:
            self.assertTrue(c["evidence"], c["clause"])
            for r in c["evidence"]:
                self.assertIn(r, refs)

    def test_blocked_has_two_blocking_checks_and_evidence_quotes(self):
        self.w.run("PR-1041")
        out = self.w.run("PR-1042")
        self.assertEqual(out["outcome"], "BLOCKED")
        self.assertEqual(out["primary_reason"], "P-3")
        rec = self._compile(out["conversation_id"])
        by = {c["clause"]: c for c in rec["checks"]}
        self.assertEqual(by["P-3"]["status"], "FAIL")
        self.assertEqual(by["P-8"]["status"], "FAIL")
        self.assertEqual(by["P-2"]["status"], "PASS")
        self.assertTrue(rec["short_answer"].startswith("Blocked."))
        # quotes come from the Meko chunks
        kinds = {e["kind"] for e in rec["evidence"]}
        self.assertIn("policy_clause", kinds)
        self.assertIn("vendor_register", kinds)
        self.assertIn("budget", kinds)
        # precedent memory from PR-1041 was found
        self.assertTrue(any(p.get("decision_id") == "PR-1041" for p in rec["precedents"]))
        self.assertTrue(replay_record(rec)["match"])

    def test_fault_then_resume(self):
        out = self.w.run("PR-1046")
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["failed_phase"], "evidence")
        # one failed turn + one intake turn in the trace
        conv = self.fk.call_tool("conversation_get", {"conversation_id": out["conversation_id"],
                                                      "agent_id": "sightline:orchestrator",
                                                      "include_messages": True})["data"]
        self.assertEqual(len(conv["messages"]), 2)
        self.assertEqual(conv["messages"][1]["metadata"]["status"], "failed")

        res = self.w.resume("PR-1046")
        self.assertEqual(res["status"], "resumed")
        self.assertEqual(res["outcome"], "ALLOWED")
        self.assertEqual(res["attempt"], 2)

        rec = self._compile(out["conversation_id"])
        self.assertEqual(len(rec["trail"]), 7)
        phases = [(t["phase"], t["attempt"], t["status"]) for t in rec["trail"]]
        self.assertEqual(phases[1], ("evidence", 1, "failed"))
        self.assertEqual(phases[2], ("evidence", 2, "ok"))
        self.assertTrue(rec["resume"]["interrupted"])
        self.assertTrue(rec["resume"]["resumed"])
        self.assertEqual(rec["resume"]["steps_not_repeated"], ["intake"])
        self.assertTrue(replay_record(rec)["match"])

    def test_incomplete_request_returns_at_intake(self):
        out = self.w.run("PR-1060")
        self.assertEqual(out["outcome"], "MODIFIED")
        self.assertEqual(out["primary_reason"], "P-10")
        rec = self._compile(out["conversation_id"])
        self.assertEqual(len(rec["checks"]), 1)
        self.assertEqual(rec["checks"][0]["clause"], "P-10")
        self.assertTrue(rec["budget"]["skipped"])
        self.assertEqual(len(rec["trail"]), 5)  # no policy turn
        self.assertTrue(replay_record(rec)["match"])

    def test_phased_budget_modification_commits_phase_one(self):
        self.w.run("PR-1041")
        out = self.w.run("PR-1057")
        self.assertEqual(out["outcome"], "MODIFIED")
        self.assertEqual(out["approved_amount_usd"], 120000)
        self.assertEqual(self.w.ledger.row("E-510")["remaining"], 0)
        rec = self._compile(out["conversation_id"])
        self.assertEqual(rec["budget"]["commit"], 120000)

    def test_memory_is_written_for_each_decision(self):
        self.w.run("PR-1041")
        self.w.run("PR-1042")
        self.assertEqual(len(self.fk.memories), 2)
        self.assertIn("[PR-1042] BLOCKED", self.fk.memories[1]["memory"])
        self.assertEqual(self.fk.memories[1]["metadata"]["outcome"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
