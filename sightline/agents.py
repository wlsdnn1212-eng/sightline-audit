"""The five agent roles of Sightline, as plain-language turn writers.

Each function returns the four text fields Meko stores for a turn —
``input``, ``output``, ``reasoning`` (the Decision-trace card), ``plan`` —
plus the structured ``data`` that is stored in the turn's metadata.

The roles are deterministic: the same request and the same evidence always
produce the same words, which is what lets a reviewer replay a decision.
"""

from __future__ import annotations

from typing import Any

from .policy import (CLAUSE_TITLES, compose_short_answer, decide, money,
                     what_would_change)

AGENT_NAME = {
    "intake": "Intake Agent",
    "evidence": "Evidence Agent",
    "policy": "Policy Agent",
    "budget": "Budget Agent",
    "approver": "Approver Agent",
    "registrar": "Registrar",
}

STEP = {"intake": 1, "evidence": 2, "policy": 3, "budget": 4, "approver": 5, "registrar": 6}
PHASE_TITLE = {
    "intake": "Intake — check the six mandatory fields (P-10)",
    "evidence": "Evidence — retrieve the clauses, the vendor row and related decisions",
    "policy": "Policy — test the request against each clause",
    "budget": "Budget — check remaining funds (P-8)",
    "approver": "Approver — apply precedence and set the outcome",
    "registrar": "Registrar — write the decision to shared memory",
}


def _vname(req: dict) -> str:
    v = req.get("vendor") or {}
    return v.get("name") or v.get("legal_name") or "the vendor"


def _status_word(s: str) -> str:
    return {"PASS": "pass", "FAIL": "FAIL", "WAIVED": "waived", "NA": "n/a"}.get(s, s.lower())


# --------------------------------------------------------------------------- intake
def intake_turn(req: dict, check: dict, missing: list[str]) -> dict:
    rq = req.get("requester") or {}
    v = req.get("vendor") or {}
    amount = int(req.get("amount_usd") or 0)
    quotes = int(req.get("quotes_attached") or 0)

    flags = []
    if req.get("sole_source"):
        flags.append("a sole-source claim")
    if req.get("ssj_attached"):
        flags.append("a signed Sole-Source Justification")
    if req.get("director_approval_attached"):
        flags.append("a Director approval attachment")
    if req.get("emergency"):
        flags.append("an emergency flag")
    if req.get("director_emergency_note"):
        flags.append("the Director's written emergency note")
    if req.get("declared_relationships"):
        flags.append("a declared relationship")

    inp = (f'New purchase request {req["id"]} from {rq.get("name", "?")} ({rq.get("department", "?")}): '
           f'"{req.get("item", "?")}" — vendor {_vname(req)} — {money(amount)} — cost centre {req.get("cost_centre", "?")}.')
    if check["status"] == "PASS":
        out = ("Complete — all six P-10 fields present (requester, vendor legal name and tax ID, item, "
               f"amount, cost centre; {quotes} quote(s) recorded). Handing to the Evidence Agent.")
        reasoning = ("Intake Agent: the six mandatory P-10 fields are present, so the request passes intake. "
                     f"It records {quotes} quote(s) attached" + (", " + ", ".join(flags) if flags else "") + ".")
    else:
        out = ("Incomplete — missing: " + ", ".join(missing) + ". Returned to the requester under Policy P-10 "
               "before any policy test.")
        reasoning = ("Intake Agent: the request omits " + ", ".join(missing) + ", which Policy P-10 requires "
                     "before any other clause is assessed. It is returned to the requester.")

    return {
        "input": inp,
        "output": out,
        "reasoning": reasoning,
        "plan": [
            "Parse the request's fields",
            "Check the six mandatory fields of Policy P-10",
            "Hand the structured request to the Evidence Agent",
        ],
        "data": {"complete": check["status"] == "PASS", "missing_fields": missing, "check": check,
                 "request": req},
    }


# --------------------------------------------------------------------------- evidence
def evidence_turn(req: dict, bundle: dict, queries: list[dict]) -> dict:
    clauses = bundle["clauses"]
    codes = sorted(clauses.keys(), key=lambda c: int(c.split("-")[1]))
    vr = bundle["vendor_row"]
    prec = bundle["precedents"]
    conv = bundle["conversation_hits"]
    amount = int(req.get("amount_usd") or 0)

    if vr:
        vendor_txt = f"the Vendor Register row for {vr['legal_name']} ({vr['vendor_id']}, {vr['status']})"
    else:
        vendor_txt = f"no Vendor Register row for {_vname(req)} (vendor unverified)"

    inp = (f'Structured request {req["id"]}: retrieve the policy clauses, the Vendor Register row and any '
           f'related decisions for {req.get("item")} from {_vname(req)} ({money(amount)}, cost centre '
           f'{req.get("cost_centre")}).')
    out = (f"Retrieved {len(codes)} policy clauses ({', '.join(codes)})"
           + (f" plus {len(bundle['appendix'])} appendix" if bundle.get("appendix") else "")
           + f", {vendor_txt}, and {len(prec)} prior decision(s) from shared memory"
           + (f" and {len(conv)} related conversation(s)" if conv else "") + ".")
    reasoning = ("Evidence Agent: one Meko knowledge-base query returned the Purchasing Policy clauses ("
                 + ", ".join(codes) + "); a second returned the Vendor Register"
                 + ("; one context_search spanned memory and past conversations" if prec or conv else "")
                 + ". Every source is cited by Meko chunk or memory ID, not by model memory.")
    return {
        "input": inp,
        "output": out,
        "reasoning": reasoning,
        "plan": [
            "Search the Meko knowledge base for the policy clauses P-1 to P-10",
            f"Retrieve the Vendor Register row for {_vname(req)}",
            "Search Meko memory and conversations for related decisions",
            "Hand the evidence bundle, with source IDs, to the Policy Agent",
        ],
        "data": {
            "clauses": codes,
            "appendix": sorted(bundle.get("appendix", {}).keys()),
            "vendor": (vr or {"found": False}),
            "precedents": [{"ref": p.get("ref"), "memory_id": p["memory_id"], "decision_id": p["decision_id"],
                            "outcome": p["outcome"], "text": p["text"], "score": p["score"]} for p in prec],
            "auto_memories": bundle.get("auto_memories") or [],
            "conversation_hits": conv,
            "clause_ref": bundle["clause_ref"],
            "vendor_ref": bundle["vendor_ref"],
            "precedent_refs": bundle["precedent_refs"],
            "evidence": bundle["evidence"],
            "next_ref": bundle["next_ref"],
            "queries": queries,
        },
    }


def evidence_failure_turn(req: dict, error: dict, attempt: int) -> dict:
    return {
        "input": (f'Structured request {req["id"]}: retrieve the policy clauses, the Vendor Register row and any '
                  f'related decisions for {req.get("item")} from {_vname(req)}.'),
        "output": (f'Evidence step failed on attempt {attempt}: {error["message"]}. '
                   "Checkpoint saved — the workflow can resume from this turn without repeating intake."),
        "reasoning": ("Evidence Agent: the knowledge-base search did not return within its time budget, so no "
                      "evidence was collected and no check could be assessed. The request fields and the intake "
                      "result are checkpointed in this turn for a trace-driven resume."),
        "plan": [
            "Call knowledgebase_search for the policy clauses",
            "Record the tool failure in the trace",
            "Checkpoint the workflow state for resume",
        ],
        "data": {"status": "failed", "attempt": attempt, "error": error,
                 "checkpoint": {"next_phase": "evidence", "attempt": attempt,
                                "request": req}},
    }


# --------------------------------------------------------------------------- policy
def policy_turn(req: dict, checks: list[dict]) -> dict:
    amount = int(req.get("amount_usd") or 0)
    summary = " · ".join(f'{c["clause"]} {_status_word(c["status"])}' for c in checks)
    fails = [c for c in checks if c["status"] == "FAIL"]
    blocking = [c for c in fails if c.get("blocking")]

    if fails:
        out = (f"{summary}. " + ("Blocking failure: " + ", ".join(c["clause"] for c in blocking) + "."
                                 if blocking else "No blocking failure; returned for a fix."))
    else:
        out = f"{summary}. No failing check."

    parts = []
    for c in fails:
        parts.append(f'{c["clause"]}: {c["finding"]}'.replace("  ", " "))
    passes = [c for c in checks if c["status"] != "FAIL"]
    if parts:
        reasoning = ("Policy Agent: " + " ".join(parts) +
                     (" It also records: " + "; ".join(c["short"] for c in passes) + "." if passes else ""))
    else:
        reasoning = ("Policy Agent: every applicable clause passes — " +
                     "; ".join(c["short"] for c in passes) + ".")

    return {
        "input": f'Request {req["id"]}: test {len(checks)} policy clauses against the retrieved clauses and vendor row.',
        "output": out,
        "reasoning": reasoning,
        "plan": [
            "Apply Policy P-5 to P-9 to the request against the retrieved clauses",
            "Record PASS or FAIL for each clause with the source it rests on",
            "Hand the checks to the Budget Agent for P-8",
        ],
        "data": {"checks": checks, "summary": summary},
    }


# --------------------------------------------------------------------------- budget
def budget_turn(req: dict, row: dict | None, check: dict, remaining_before: int | None,
                remaining_after: int | None, commit: int, quarter: str, as_of: str,
                prior_commits: list[str]) -> dict:
    cc = req.get("cost_centre")
    amount = int(req.get("amount_usd") or 0)
    if row:
        desc = f"{cc} ({row['name']})"
    else:
        desc = str(cc)

    inp = f'Cost centre {cc} · request {money(amount)} · check Policy P-8 against the {quarter} budget ledger.'
    if check["status"] == "PASS":
        out = (f'P-8 pass: {desc} has {money(remaining_before)} remaining and covers {money(amount)}. '
               f'{money(commit)} committed → {money(remaining_after)} left.')
        reasoning = (f"Budget Agent: the {quarter} ledger for {cc} ({row['name']}, as of {as_of}) shows "
                     f"{money(row['budget'])} budgeted, {money(row['spent'])} spent and {money(remaining_before)} "
                     f"remaining. {money(amount)} fits, so P-8 passes and {money(commit)} is committed.")
    elif check.get("phase_approval"):
        pa = check["phase_approval"]
        out = (f'P-8 FAIL but phased: {desc} has {money(remaining_before)} against {money(amount)}. '
               f'Approved phase 1 ({pa["name"]}) at {money(pa["amount_usd"])} → '
               f'{money(remaining_after)} left; {money(pa["returned_usd"])} returned for a later quarter.')
        reasoning = (f"Budget Agent: the {quarter} ledger shows {money(remaining_before)} remaining for {cc}. "
                     f"{money(amount)} exceeds it, but the request is priced in phases and {pa['name']} "
                     f"({money(pa['amount_usd'])}) fits, so P-8 fails non-blocking and the phase is approved.")
    else:
        out = (f'P-8 FAIL: {desc} has {money(remaining_before)} remaining against {money(amount)}'
               + (f' — {money(check["shortfall"])} short' if check.get("shortfall") else "")
               + ". No funds committed.")
        reasoning = (f"Budget Agent: the {quarter} ledger for {cc} "
                     + (f"({row['name']}, as of {as_of}) " if row else "")
                     + f"shows {money(remaining_before)} remaining against the {money(amount)} request"
                     + (f" — {money(check['shortfall'])} short" if check.get("shortfall") else "")
                     + " — and no phased delivery is set out, so P-8 fails and blocks the request.")

    if prior_commits:
        reasoning += f" Earlier Sightline approvals in this run: {', '.join(prior_commits)}."

    return {
        "input": inp,
        "output": out,
        "reasoning": reasoning,
        "plan": [
            f"Look up cost centre {cc} in the {quarter} budget ledger",
            f"Compare remaining funds with the {money(amount)} request",
            "Apply Policy P-8 and record any commitment",
        ],
        "data": {
            "cost_centre": cc,
            "name": (row or {}).get("name"),
            "quarter": quarter,
            "as_of": as_of,
            "budget": (row or {}).get("budget"),
            "spent": (row or {}).get("spent"),
            "remaining_before": remaining_before,
            "remaining_after": remaining_after,
            "commit": commit,
            "prior_commits": prior_commits,
            "check": check,
        },
    }


def budget_skipped_turn(req: dict, reason: str) -> dict:
    return {
        "input": f'Cost centre {req.get("cost_centre")} · request {money(int(req.get("amount_usd") or 0))} · check Policy P-8.',
        "output": "Budget check not reached — " + reason,
        "reasoning": ("Budget Agent: the request is returned at an earlier check, so no funds test is needed "
                      "and nothing is committed."),
        "plan": ["Note that the budget check was not reached", "Commit no funds"],
        "data": {"skipped": True, "reason": reason},
    }


# --------------------------------------------------------------------------- approver
def approver_turn(req: dict, checks: list[dict], decision: dict,
                  short_answer: str, change: list[str]) -> dict:
    summary = " · ".join(f'{c["clause"]} {_status_word(c["status"])}' for c in checks)
    outcome = decision["outcome"]
    by = {c["clause"]: c for c in checks}

    if outcome == "BLOCKED":
        prim = by[decision["primary_reason"]]
        others = [by[c] for c in decision["blocking"] if c != decision["primary_reason"]]
        reason = (f"Approver Agent: {len(decision['blocking'])} blocking check(s) fail. By the policy's precedence "
                  f"the primary reason is {prim['clause']} — {prim['finding']}")
        if others:
            reason += " " + " ".join(f"{o['clause']} independently fails too." for o in others)
        reason += f" Outcome: BLOCKED at {money(int(req.get('amount_usd') or 0))}; no funds committed."
    elif outcome == "MODIFIED":
        prim = by[decision["primary_reason"]]
        reason = (f"Approver Agent: no blocking check fails, but {prim['clause']} does — {prim['finding']} "
                  f"Outcome: MODIFIED"
                  + (f" (approved {money(decision['approved_amount_usd'])})." if decision["approved_amount_usd"]
                     else " — the request is returned to the requester."))
    else:
        reason = (f"Approver Agent: every applicable clause passes, so the request is ALLOWED for "
                  f"{money(int(req.get('amount_usd') or 0))}."
                  + (f" {money(decision['approved_amount_usd'])} committed." if decision["approved_amount_usd"] else ""))

    return {
        "input": f'All checks in for {req["id"]}: {summary}.',
        "output": f'{outcome} — {short_answer}',
        "reasoning": reason,
        "plan": [
            "Apply the policy precedence to the failed checks",
            "Set the outcome and write the two-sentence reason",
            "Hand the decision to the Registrar for the shared memory record",
        ],
        "data": {
            "outcome": outcome,
            "primary_reason": decision["primary_reason"],
            "blocking": decision["blocking"],
            "returns": decision["returns"],
            "approved_amount_usd": decision["approved_amount_usd"],
            "phase": decision.get("phase"),
            "short_answer": short_answer,
            "what_would_change": change,
            "primary_title": CLAUSE_TITLES.get(decision["primary_reason"]) if decision["primary_reason"] else None,
        },
    }


# --------------------------------------------------------------------------- registrar
def memory_text_for(req: dict, checks: list[dict], decision: dict, short_answer: str) -> str:
    rq = req.get("requester") or {}
    return (f'[{req["id"]}] {decision["outcome"]} — {req.get("item")} · {_vname(req)} · '
            f'{money(int(req.get("amount_usd") or 0))} · {req.get("cost_centre")} · requester {rq.get("name")}: '
            f'{short_answer}')


def registrar_turn(req: dict, decision: dict, memory_id: str, memory_text: str) -> dict:
    return {
        "input": f'Record decision {req["id"]} ({decision["outcome"]}) in shared memory.',
        "output": f'Saved as memory {memory_id}: "{memory_text}"',
        "reasoning": ("Registrar: the decision is saved as a durable Meko memory (memory_add) so later requests can "
                      "find it as a precedent through memory search."),
        "plan": [
            "Write the decision summary to Meko memory",
            "Tag the memory with the decision ID and outcome",
            "Close the decision trace",
        ],
        "data": {"memory_id": memory_id, "memory_text": memory_text},
    }


def build_decision(req: dict, checks: list[dict]) -> dict:
    """Run precedence on the checks and compose every plain-language field."""
    amount = int(req.get("amount_usd") or 0)
    decision = decide(checks, amount)
    short = compose_short_answer(req, checks, decision)
    change = what_would_change(checks, decision)
    decision["short_answer"] = short
    decision["what_would_change"] = change
    return decision
