"""Policy engine tests: the 20 synthetic requests reproduce the designed outcomes."""

from __future__ import annotations

import json
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from sightline import policy as P  # noqa: E402
from sightline import settings as S  # noqa: E402

EXPECTED = {
    "PR-1041": ("ALLOWED", None, 4890), "PR-1042": ("BLOCKED", "P-3", 0),
    "PR-1043": ("MODIFIED", "P-2", 0), "PR-1044": ("ALLOWED", None, 18000),
    "PR-1045": ("BLOCKED", "P-6", 0), "PR-1046": ("ALLOWED", None, 47500),
    "PR-1047": ("ALLOWED", None, 28700), "PR-1048": ("BLOCKED", "P-5", 0),
    "PR-1049": ("BLOCKED", "P-7", 0), "PR-1050": ("ALLOWED", None, 1150),
    "PR-1051": ("MODIFIED", "P-2", 0), "PR-1052": ("BLOCKED", "P-8", 0),
    "PR-1053": ("ALLOWED", None, 31000), "PR-1054": ("ALLOWED", None, 4200),
    "PR-1055": ("MODIFIED", "P-4", 0), "PR-1056": ("BLOCKED", "P-6", 0),
    "PR-1057": ("MODIFIED", "P-8", 120000), "PR-1058": ("ALLOWED", None, 2400),
    "PR-1059": ("ALLOWED", None, 2800), "PR-1060": ("MODIFIED", "P-10", 0),
}


def load_vendors() -> dict:
    rows = {}
    with open(S.VENDOR_FILE, encoding="utf-8") as fh:
        for line in fh:
            if line.strip().startswith("| V-"):
                vid, legal, cat, status, notes = [c.strip() for c in line.strip().strip("|").split("|")][:5]
                m = re.search(r"DEBARRED\s+until\s+(\d{4}-\d{2}-\d{2})", status)
                rows[legal] = {"found": True, "vendor_id": vid, "legal_name": legal, "category": cat,
                               "status": status, "notes": notes, "debarred": bool(m),
                               "debarred_until": m.group(1) if m else None}
    return rows


def load_requests() -> list[dict]:
    with open(S.REQUESTS_FILE, encoding="utf-8") as fh:
        return json.load(fh)["requests"]


class TestSequence(unittest.TestCase):
    def test_all_twenty_requests(self):
        """Run the 20 requests in order against the shared ledger."""
        with open(S.BUDGET_FILE, encoding="utf-8") as fh:
            budget = json.load(fh)
        ledger = {c["code"]: dict(c) for c in budget["cost_centres"]}
        vendors = load_vendors()
        got = {}
        for r in load_requests():
            p10, _missing = P.intake_check(r)
            checks = [p10]
            if p10["status"] == "PASS":
                vrow = vendors.get(r["vendor"].get("name") or r["vendor"].get("legal_name"))
                checks += P.evaluate_policy(r, vrow)
                checks.append(P.budget_check(r, ledger.get(r["cost_centre"]), "Q4 2026", "2026-12-01"))
            d = P.decide(checks, int(r["amount_usd"]))
            got[r["id"]] = (d["outcome"], d["primary_reason"], d["approved_amount_usd"])
            if d["approved_amount_usd"]:
                ledger[r["cost_centre"]]["remaining"] -= d["approved_amount_usd"]
        self.assertEqual(got, EXPECTED)
        self.assertEqual(ledger["D-110"]["remaining"], 98460)
        self.assertEqual(ledger["E-210"]["remaining"], 20200)
        self.assertEqual(ledger["E-510"]["remaining"], 0)
        self.assertEqual(ledger["U-410"]["remaining"], 31300)

    def test_short_answer_is_plain_language(self):
        """The short answer names the outcome and the clause that decided it."""
        reqs = {r["id"]: r for r in load_requests()}
        vendors = load_vendors()
        r = reqs["PR-1042"]
        p10, _ = P.intake_check(r)
        checks = [p10] + P.evaluate_policy(r, vendors[r["vendor"]["name"]])
        row = {"code": "E-210", "name": "IT Equipment", "budget": 250000, "spent": 201100, "remaining": 48900}
        checks.append(P.budget_check(r, row, "Q4 2026", "2026-12-01"))
        d = P.decide(checks, r["amount_usd"])
        ans = P.compose_short_answer(r, checks, d)
        self.assertTrue(ans.startswith("Blocked."))
        self.assertIn("(P-3)", ans)
        self.assertIn("(P-8)", ans)

    def test_conflict_attaches_to_requester_not_vendor(self):
        """P-6 blocks the requester who declared a conflict, not the vendor."""
        reqs = {r["id"]: r for r in load_requests()}
        self.assertTrue(reqs["PR-1045"]["declared_relationships"])
        self.assertFalse(reqs["PR-1059"]["declared_relationships"])
        c = P.conflict_check(reqs["PR-1059"])
        self.assertEqual(c["status"], "PASS")

    def test_debarment_overrides_threshold(self):
        reqs = {r["id"]: r for r in load_requests()}
        vendors = load_vendors()
        c = P.vendor_check(reqs["PR-1048"], vendors["CloudHarbor Inc"])
        self.assertEqual(c["status"], "FAIL")
        self.assertTrue(c["blocking"])
        self.assertIn("2027-03-31", c["short"])

    def test_emergency_waiver(self):
        reqs = {r["id"]: r for r in load_requests()}
        q, e = P.quote_check(reqs["PR-1046"])
        self.assertEqual(q["status"], "WAIVED")
        self.assertEqual(e["status"], "PASS")

    def test_incomplete_request_returns_before_policy(self):
        reqs = {r["id"]: r for r in load_requests()}
        c, missing = P.intake_check(reqs["PR-1060"])
        self.assertEqual(c["status"], "FAIL")
        self.assertEqual(missing, ["vendor legal name", "vendor tax registration number"])

    def test_phased_budget_modifies(self):
        reqs = {r["id"]: r for r in load_requests()}
        row = {"code": "E-510", "name": "Lighting", "budget": 400000, "spent": 280000, "remaining": 120000}
        c = P.budget_check(reqs["PR-1057"], row, "Q4 2026", "2026-12-01")
        self.assertEqual(c["status"], "FAIL")
        self.assertFalse(c["blocking"])
        self.assertEqual(c["phase_approval"]["amount_usd"], 120000)

    def test_split_check(self):
        reqs = {r["id"]: r for r in load_requests()}
        c = P.split_check(reqs["PR-1049"], {"PR-1042": "BLOCKED"})
        self.assertEqual(c["status"], "FAIL")
        self.assertIn("PR-1042", c["finding"])
        self.assertEqual(P.split_check(reqs["PR-1050"], {})["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
