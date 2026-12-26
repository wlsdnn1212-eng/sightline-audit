"""Compile a DecisionRecord (the "why card") from a Meko conversation alone.

``compile_record`` is a pure function of what Meko returns for one
conversation — its turns, their reasoning, plan and structured metadata.
Nothing is read from the local state files, so the record can be rebuilt (and
re-verified) from the datapack at any time.
"""

from __future__ import annotations

from typing import Any

import re

from . import agents
from .digest import record_digest
from .policy import money, read_seconds


def _md(m: dict) -> dict:
    md = m.get("metadata") or {}
    return md if isinstance(md, dict) else {}


def _vname(req: dict) -> str:
    v = req.get("vendor") or {}
    return v.get("name") or v.get("legal_name") or "the vendor"


def compile_record(conv: dict, langfuse_project_id: str | None = None) -> dict:
    msgs = list(conv.get("messages") or [])
    msgs.sort(key=lambda m: (m.get("created_at") or "", m.get("message_id") or ""))

    intake = evidence = policy_d = budget = approver = registrar = None
    failed: list[dict] = []
    trail: list[dict] = []

    for m in msgs:
        md = _md(m)
        phase = md.get("phase")
        data = md.get("data") or {}
        status = md.get("status", "ok")
        trail.append({
            "message_id": m.get("message_id"),
            "phase": phase,
            "step": md.get("step"),
            "agent": md.get("agent"),
            "agent_name": md.get("agent_name") or agents.AGENT_NAME.get(phase, phase),
            "attempt": md.get("attempt", 1),
            "status": status,
            "input": m.get("input"),
            "output": m.get("output"),
            "reasoning": m.get("reasoning"),
            "plan": m.get("plan") or [],
            "duration_ms": md.get("duration_ms"),
            "started_at": md.get("started_at"),
            "created_at": m.get("created_at"),
            "tool_calls": md.get("tool_calls") or [],
        })
        if status == "failed":
            failed.append({"phase": phase, "attempt": md.get("attempt", 1), "data": data,
                           "message_id": m.get("message_id"), "created_at": m.get("created_at")})
            continue
        if phase == "intake":
            intake = data
        elif phase == "evidence":
            evidence = data
        elif phase == "policy":
            policy_d = data
        elif phase == "budget":
            budget = data
        elif phase == "approver":
            approver = data
        elif phase == "registrar":
            registrar = data

    if intake is None or evidence is None or approver is None:
        raise ValueError(f"conversation {conv.get('id')} is incomplete — cannot compile a record")

    req = intake["request"]
    amount = int(req.get("amount_usd") or 0)
    vname = _vname(req)

    checks: list[dict] = [intake["check"]]
    if policy_d and policy_d.get("checks"):
        checks += policy_d["checks"]
    if budget and budget.get("check"):
        checks.append(budget["check"])

    ev_items: list[dict] = list(evidence.get("evidence") or [])
    if budget and budget.get("evidence"):
        ev_items += budget["evidence"]

    # make sure every check cites its clause even if the ref was attached later
    by_clause_ref = {e.get("clause"): e.get("ref") for e in ev_items if e.get("kind") == "policy_clause"}
    for c in checks:
        if not c.get("evidence"):
            ref = by_clause_ref.get(c["clause"])
            c["evidence"] = [ref] if ref else []

    outcome = approver["outcome"]
    primary = approver.get("primary_reason")
    by = {c["clause"]: c for c in checks}

    precedent_notes: list[dict] = []
    for p in evidence.get("precedents") or []:
        ptext = p.get("text") or ""
        m = re.search(r"\((P-\d+)\)", ptext)
        clause = m.group(1) if m else None
        cur = by.get(clause) if clause else None
        po, did = p.get("outcome"), p.get("decision_id")
        if po == "BLOCKED" and clause and cur and cur["status"] == "PASS":
            if clause == "P-6":
                note = (f"{did} was blocked for a conflict declared by that request's requester (P-6). "
                        "P-6 attaches to the requester, not to the vendor, and this request declares no "
                        "conflict — the precedent does not block it.")
            else:
                note = (f"{did} was blocked under {clause}. This request passes {clause} on its own evidence, "
                        "so the precedent does not apply.")
        elif po == "BLOCKED" and clause and cur and cur["status"] == "FAIL":
            note = f"Consistent with {did}: the same clause {clause} fails here too."
        elif po == "ALLOWED":
            note = f"Earlier decision {did} for the same vendor was ALLOWED — consistent treatment."
        else:
            note = f"Related earlier decision {did} ({po}) — reviewed."
        precedent_notes.append({"ref": p.get("ref"), "decision_id": did, "outcome": po,
                                "clause": clause, "note": note})
    reason_short = by[primary]["short"] if primary and primary in by else (
        "meets every applicable clause" if outcome == "ALLOWED" else "")

    read_bits = [approver.get("short_answer") or ""] + [c.get("finding", "") for c in checks] + \
                list(approver.get("what_would_change") or [])

    resume_info = None
    if failed:
        ev_turn = next((t for t in trail if t["phase"] == "evidence" and t["status"] == "ok"), None)
        resume_info = {
            "interrupted": True,
            "failed_at": failed[-1]["phase"],
            "failed_attempt": failed[-1]["attempt"],
            "failed_message_id": failed[-1]["message_id"],
            "error": (failed[-1]["data"].get("error") or {}),
            "resumed": ev_turn is not None,
            "resumed_attempt": ev_turn["attempt"] if ev_turn else None,
            "resumed_message_id": ev_turn["message_id"] if ev_turn else None,
            "steps_not_repeated": ["intake"],
        }

    record: dict[str, Any] = {
        "decision_id": req["id"],
        "title": f'{req["item"]} · {vname} · {money(amount)}',
        "submitted_at": req.get("submitted_at"),
        "request": req,
        "vendor_row": evidence.get("vendor"),
        "requester": req.get("requester"),
        "department": (req.get("requester") or {}).get("department"),
        "item": req.get("item"),
        "vendor": vname,
        "amount_usd": amount,
        "cost_centre": req.get("cost_centre"),
        "cost_centre_name": (budget or {}).get("name") if budget else None,
        "outcome": outcome,
        "primary_reason": primary,
        "primary_reason_title": approver.get("primary_title"),
        "reason_short": reason_short,
        "short_answer": approver.get("short_answer"),
        "read_seconds": read_seconds(read_bits),
        "checks": checks,
        "evidence": ev_items,
        "precedents": evidence.get("precedents") or [],
        "precedent_notes": precedent_notes,
        "what_would_change": approver.get("what_would_change") or [],
        "approved_amount_usd": approver.get("approved_amount_usd") or 0,
        "phase": approver.get("phase"),
        "budget": {
            "quarter": (budget or {}).get("quarter"),
            "as_of": (budget or {}).get("as_of"),
            "budget": (budget or {}).get("budget"),
            "spent": (budget or {}).get("spent"),
            "remaining_before": (budget or {}).get("remaining_before"),
            "remaining_after": (budget or {}).get("remaining_after"),
            "commit": (budget or {}).get("commit"),
            "skipped": bool((budget or {}).get("skipped")),
        },
        "memory": (registrar or {}).get("memory_id"),
        "resume": resume_info,
        "trail": trail,
        "meko": {
            "conversation_id": conv.get("id"),
            "owner_agent": conv.get("agent_id"),
            "title": conv.get("title"),
            "turns": len(msgs),
            "updated_at": conv.get("updated_at"),
            "langfuse_project_id": langfuse_project_id,
        },
    }
    record["digest"] = record_digest(record)
    return record


def bind_prior_outcomes(records: list[dict]) -> None:
    """Nothing to mutate: prior outcomes were recorded in the trace at run time."""
    return None
