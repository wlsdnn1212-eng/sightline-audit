"""Replay: re-run the deterministic policy engine from the recorded evidence alone.

No Meko call is made.  The replay reads the request, the Vendor Register row and
the budget ledger row that the trace recorded, recomputes every check and the
outcome, and compares it with the recorded decision.
"""

from __future__ import annotations

from . import policy as P


def replay_record(rec: dict) -> dict:
    req = rec["request"]
    amount = int(req.get("amount_usd") or 0)
    p10, _missing = P.intake_check(req)
    checks = [p10]
    if p10["status"] == "PASS":
        checks += P.evaluate_policy(req, rec.get("vendor_row"), None)
        b = rec.get("budget") or {}
        if not b.get("skipped") and b.get("remaining_before") is not None:
            row = {"code": req.get("cost_centre"), "name": rec.get("cost_centre_name"),
                   "budget": b.get("budget"), "spent": b.get("spent"),
                   "remaining": b.get("remaining_before")}
            checks.append(P.budget_check(req, row, b.get("quarter") or "", b.get("as_of") or ""))
    decision = P.decide(checks, amount)

    rec_status = {c["clause"]: c["status"] for c in rec["checks"]}
    new_status = {c["clause"]: c["status"] for c in checks}
    common = [cl for cl in rec_status if cl in new_status]
    status_match = all(rec_status[cl] == new_status[cl] for cl in common) and set(rec_status) == set(new_status)
    outcome_match = decision["outcome"] == rec["outcome"] and decision["primary_reason"] == rec.get("primary_reason")
    return {
        "decision_id": rec["decision_id"],
        "match": bool(outcome_match and status_match),
        "recorded_outcome": rec["outcome"],
        "replayed_outcome": decision["outcome"],
        "recorded_primary": rec.get("primary_reason"),
        "replayed_primary": decision["primary_reason"],
        "clauses_compared": len(common),
        "clause_status_match": status_match,
    }
