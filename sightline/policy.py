"""Deterministic policy engine for City of Riversea procurement pre-screening.

Every check is a pure function of the request and the evidence bundle (the
retrieved policy clauses, the Vendor Register row and the budget ledger row).
No model decides anything: the same inputs always produce the same checks and
the same outcome, which is what makes the trace replayable.
"""

from __future__ import annotations

import re
from typing import Any

DELEGATED_MAX = 5000      # P-1: up to and including USD 5,000
DIRECTOR_MIN = 25000      # P-3: above USD 25,000
QUOTES_REQUIRED = 3       # P-2
BLOCK_ORDER = ["P-5", "P-6", "P-7", "P-3", "P-8"]

CLAUSE_TITLES = {
    "P-1": "Delegated buyer — low-value purchases (USD 5,000 or less)",
    "P-2": "Competitive quotes — three-quote rule (above USD 5,000, up to USD 25,000)",
    "P-3": "Director approval — purchases above USD 25,000",
    "P-4": "Sole-source justification",
    "P-5": "Debarment",
    "P-6": "Conflict of interest",
    "P-7": "Splitting and consolidation avoidance",
    "P-8": "Budget availability",
    "P-9": "Emergency purchases",
    "P-10": "Request completeness",
}


def money(n: float) -> str:
    return f"USD {int(n):,}"


def _check(clause: str, status: str, short: str, finding: str,
           guidance: str | None = None, blocking: bool = False, **extra: Any) -> dict:
    d: dict[str, Any] = {
        "clause": clause,
        "title": CLAUSE_TITLES[clause],
        "status": status,
        "short": short,
        "finding": finding,
        "guidance": guidance,
        "blocking": bool(blocking) if status == "FAIL" else False,
    }
    d.update(extra)
    return d


# --------------------------------------------------------------------------- P-10
def intake_check(req: dict) -> tuple[dict, list[str]]:
    """Policy P-10 — the six mandatory fields. Returns (check, missing_fields)."""
    missing: list[str] = []
    rq = req.get("requester") or {}
    if not str(rq.get("name") or "").strip():
        missing.append("requester name")
    if not str(rq.get("department") or "").strip():
        missing.append("requester department")
    v = req.get("vendor") or {}
    if not str(v.get("legal_name") or "").strip():
        missing.append("vendor legal name")
    if not str(v.get("tax_id") or "").strip():
        missing.append("vendor tax registration number")
    if not str(req.get("item") or "").strip():
        missing.append("item or service description")
    amount = req.get("amount_usd")
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount <= 0:
        missing.append("amount in USD")
    if not str(req.get("cost_centre") or "").strip():
        missing.append("cost centre code")
    if req.get("quotes_attached") is None:
        missing.append("quotes or waiver record")

    if missing:
        c = _check(
            "P-10", "FAIL",
            f"missing {', '.join(missing)} required by Policy P-10",
            "The request does not state: " + ", ".join(missing) + ". Policy P-10 requires the "
            "requester, the vendor's legal name and tax registration number, the item, the "
            "amount, the cost centre and a quote record.",
            "Add the missing field(s) — " + ", ".join(missing) + " — and re-submit (P-10).",
            blocking=False,
            missing=missing,
        )
        return c, missing

    c = _check(
        "P-10", "PASS",
        "all six P-10 fields present",
        "Requester, vendor legal name and tax registration number, item or service, amount, "
        "cost centre and quote record are all stated on the request.",
    )
    return c, missing


# --------------------------------------------------------------------------- P-5
def vendor_check(req: dict, vendor_row: dict | None) -> dict:
    vname = (req.get("vendor") or {}).get("name") or (req.get("vendor") or {}).get("legal_name") or "the vendor"
    if not vendor_row or not vendor_row.get("found"):
        return _check(
            "P-5", "FAIL",
            f"{vname} is not in the Vendor Register (P-5)",
            f'Vendor "{vname}" does not appear in the Vendor Register extract, so its status '
            "cannot be verified.",
            "Register the vendor, or re-quote with an Active vendor (P-5).",
            blocking=True,
        )
    vid = vendor_row.get("vendor_id", "")
    legal = vendor_row.get("legal_name", vname)
    if vendor_row.get("debarred"):
        until = vendor_row.get("debarred_until") or "the end of the debarment"
        note = vendor_row.get("notes") or ""
        return _check(
            "P-5", "FAIL",
            f"{legal} is debarred until {until} (P-5)",
            f"{legal} ({vid}) is listed as DEBARRED until {until} in the Vendor Register"
            + (f" — {note}" if note else "."),
            f"No purchase, order or renewal may be placed with {legal} before {until} (P-5). "
            "Re-quote with an Active vendor.",
            blocking=True,
        )
    return _check(
        "P-5", "PASS",
        f"vendor {legal} is Active (P-5)",
        f"{legal} ({vid}) is Active in the Vendor Register"
        + (f" ({vendor_row.get('category')})." if vendor_row.get("category") else "."),
    )


# --------------------------------------------------------------------------- P-6
def conflict_check(req: dict) -> dict:
    rels = [r for r in (req.get("declared_relationships") or []) if str(r).strip()]
    if rels:
        return _check(
            "P-6", "FAIL",
            "the requester declared a conflict of interest (P-6)",
            "The request declares: " + "; ".join(rels) + ".",
            "Blocked and referred to the Ethics Officer for review (P-6). The restriction attaches "
            "to the requester who declared the relationship, not to the vendor.",
            blocking=True,
            declared=rels,
        )
    return _check(
        "P-6", "PASS",
        "no conflict of interest declared (P-6)",
        "No relationship between the requester and the vendor was declared on the request.",
    )


# --------------------------------------------------------------------------- P-7
_SPLIT_RE = re.compile(r"\bsplit(?:ting)?\b", re.IGNORECASE)


def split_check(req: dict, prior_outcomes: dict[str, str] | None = None) -> dict:
    notes = str(req.get("notes") or "")
    linked = req.get("linked_request")
    is_split = bool(_SPLIT_RE.search(notes)) and ("threshold" in notes.lower() or "under" in notes.lower())
    if is_split:
        linked_txt = ""
        if linked:
            po = (prior_outcomes or {}).get(linked)
            linked_txt = f" The request links to {linked}" + (f", recorded as {po}." if po else ".")
        return _check(
            "P-7", "FAIL",
            "the request splits a requirement to stay under the USD 25,000 Director threshold (P-7)",
            f'The request notes state: "{notes}".' + linked_txt,
            "Submit the requirement as one order with the Director's approval (P-3); dividing it to "
            "stay below a threshold is prohibited (P-7).",
            blocking=True,
            linked_request=linked,
        )
    return _check(
        "P-7", "PASS",
        "no split-order signal (P-7)",
        "Nothing in the request notes indicates that the requirement was divided to stay under a threshold.",
    )


# --------------------------------------------------------------------------- P-3
def director_check(req: dict) -> dict:
    amount = int(req.get("amount_usd") or 0)
    if amount <= DIRECTOR_MIN:
        return _check(
            "P-3", "PASS",
            f"below the USD 25,000 Director-approval threshold (P-3)",
            f"{money(amount)} is at or below the USD 25,000 threshold of P-3 — Director approval "
            "is not required.",
            not_applicable=True,
        )
    emergency = bool(req.get("emergency")) and bool(req.get("director_emergency_note"))
    if req.get("director_approval_attached"):
        return _check(
            "P-3", "PASS",
            "Director approval attached (P-3)",
            f"{money(amount)} is above USD 25,000 and the Director's written approval is recorded "
            "as attached to the request.",
        )
    if emergency:
        return _check(
            "P-3", "PASS",
            "the Director's emergency note satisfies P-3 (P-9)",
            f"{money(amount)} is above USD 25,000; the request is an emergency and the Director's "
            "written emergency note is attached, which satisfies P-3 under P-9.",
        )
    return _check(
        "P-3", "FAIL",
        f"the {money(amount)} request is above USD 25,000 with no Director approval attached (P-3)",
        f"{money(amount)} is above the USD 25,000 threshold of P-3 and the request records no "
        "Director approval attached.",
        "Attach the Department Director's written approval to the request and re-submit (P-3).",
        blocking=True,
    )


# --------------------------------------------------------------------------- P-2 / P-4 / P-9
def quote_check(req: dict) -> tuple[dict | None, dict | None]:
    """Returns (quote_or_ssj_check, emergency_check). Each may be None."""
    amount = int(req.get("amount_usd") or 0)
    quotes = int(req.get("quotes_attached") or 0)
    sole_source = bool(req.get("sole_source"))
    ssj = bool(req.get("ssj_attached"))
    emergency = bool(req.get("emergency"))
    note = bool(req.get("director_emergency_note"))

    emergency_check: dict | None = None
    if emergency:
        if note:
            emergency_check = _check(
                "P-9", "PASS",
                "emergency with the Director's written emergency note attached — quotes waived (P-9)",
                "The request is marked as an emergency and the Director's written emergency note is "
                "attached, so the three-quote requirement (P-2) is waived under P-9.",
                waived_quotes=True,
                emergency_note=note,
            )
        else:
            emergency_check = _check(
                "P-9", "FAIL",
                "marked as an emergency without the Director's written emergency note (P-9)",
                "The request is marked as an emergency but no Director's written emergency note is "
                "attached, so the quote waiver under P-9 is not available.",
                "Attach the Director's written emergency note to waive the quote requirement (P-9).",
                blocking=False,
            )

    if amount <= DELEGATED_MAX:
        return None, emergency_check  # P-1 handles low-value purchases

    if emergency and note:
        return _check(
            "P-2", "WAIVED",
            "the three-quote rule is waived by the emergency note (P-9)",
            "Emergency purchase with the Director's written emergency note attached: the three-quote "
            "requirement of P-2 is waived under P-9.",
            waived_by="P-9",
        ), emergency_check

    if sole_source:
        if ssj:
            return _check(
                "P-4", "PASS",
                "signed Sole-Source Justification attached (P-4)",
                f"{money(amount)} sole-source purchase from a single vendor; a signed Sole-Source "
                "Justification (SSJ) is attached, so P-4 is satisfied and the three-quote requirement "
                "(P-2) does not apply.",
            ), emergency_check
        return _check(
            "P-4", "FAIL",
            "a sole-source purchase above USD 5,000 has no signed Sole-Source Justification (P-4)",
            f"The request is a sole-source purchase of {money(amount)} ({quotes} quote attached) and "
            "no signed Sole-Source Justification (SSJ) is attached.",
            "Attach a signed Sole-Source Justification (P-4), or attach three written quotes (P-2).",
            blocking=False,
        ), emergency_check

    if quotes >= QUOTES_REQUIRED:
        return _check(
            "P-2", "PASS",
            f"{quotes} written quotes attached (P-2)",
            f"{quotes} written quotes from different vendors are attached — the three-quote "
            "requirement of P-2 is met.",
        ), emergency_check

    need = QUOTES_REQUIRED - quotes
    return _check(
        "P-2", "FAIL",
        f"only {quotes} of the 3 written quotes required above USD 5,000 are attached (P-2)",
        f"{quotes} written quote(s) attached — Policy P-2 requires three quotes from different "
        "vendors for purchases between USD 5,000 and USD 25,000.",
        f"Attach {need} more written {'quote' if need == 1 else 'quotes'} from a different vendor and re-submit (P-2).",
        blocking=False,
    ), emergency_check


def delegation_check(req: dict) -> dict | None:
    amount = int(req.get("amount_usd") or 0)
    if amount > DELEGATED_MAX:
        return None
    return _check(
        "P-1", "PASS",
        "within the USD 5,000 delegated-buyer threshold (P-1)",
        f"{money(amount)} is within the USD 5,000 delegated-buyer threshold: no quotes and no "
        "Director approval are required (P-1).",
    )


def evaluate_policy(req: dict, vendor_row: dict | None,
                    prior_outcomes: dict[str, str] | None = None) -> list[dict]:
    """All checks owned by the Policy Agent (everything except P-8 and P-10)."""
    checks: list[dict] = []
    checks.append(vendor_check(req, vendor_row))
    checks.append(conflict_check(req))
    checks.append(split_check(req, prior_outcomes))
    checks.append(director_check(req))
    qcheck, echeck = quote_check(req)
    deleg = delegation_check(req)
    if deleg is not None:
        checks.append(deleg)
    if qcheck is not None:
        checks.append(qcheck)
    if echeck is not None:
        checks.append(echeck)
    return checks


# --------------------------------------------------------------------------- P-8
def budget_check(req: dict, row: dict | None, quarter: str, as_of: str) -> dict:
    amount = int(req.get("amount_usd") or 0)
    cc = req.get("cost_centre")
    if row is None:
        return _check(
            "P-8", "FAIL",
            f"cost centre {cc} is not in the budget ledger (P-8)",
            f"Cost centre {cc} was not found in the {quarter} budget ledger, so funds cannot be confirmed.",
            "Confirm the cost centre code with Finance and re-submit (P-8).",
            blocking=True,
        )
    remaining = int(row["remaining"])
    if remaining >= amount:
        return _check(
            "P-8", "PASS",
            f"cost centre {cc} has {money(remaining)} remaining and covers the request (P-8)",
            f"The {quarter} ledger for {cc} ({row['name']}, as of {as_of}) shows {money(row['budget'])} "
            f"budgeted, {money(row['spent'])} spent and {money(remaining)} remaining; the request of "
            f"{money(amount)} fits.",
            remaining=remaining,
        )
    short = amount - remaining
    phases = req.get("phases") or []
    if phases:
        p1 = phases[0]
        p1_amount = int(p1.get("amount_usd") or 0)
        if p1_amount <= remaining:
            rest = amount - p1_amount
            return _check(
                "P-8", "FAIL",
                f"cost centre {cc} has only {money(remaining)} against a {money(amount)} request (P-8)",
                f"The {quarter} ledger for {cc} ({row['name']}, as of {as_of}) shows {money(remaining)} "
                f"remaining. {money(amount)} exceeds it by {money(short)}, but the request is priced in "
                f"phases and {p1.get('name')} ({money(p1_amount)}) fits within the remaining balance.",
                f"Approve {p1.get('name')} at {money(p1_amount)} within the remaining balance and "
                f"return the remainder ({money(rest)}) for a later quarter (P-8).",
                blocking=False,
                phase_approval={"name": p1.get("name"), "amount_usd": p1_amount,
                                "returned_usd": rest, "returned_phases": phases[1:]},
                remaining=remaining,
            )
    return _check(
        "P-8", "FAIL",
        f"cost centre {cc} has only {money(remaining)} left this quarter — {money(short)} short of the {money(amount)} request (P-8)",
        f"The {quarter} ledger for {cc} ({row['name']}, as of {as_of}) shows {money(row['budget'])} "
        f"budgeted, {money(row['spent'])} spent and {money(remaining)} remaining — {money(short)} short "
        f"of {money(amount)} — and the request sets out no phased delivery.",
        f"Reduce the request to {money(remaining)} or certify additional funds for {cc} (P-8).",
        blocking=True,
        remaining=remaining,
        shortfall=short,
    )


# --------------------------------------------------------------------------- decision
def decide(checks: list[dict], amount: int) -> dict:
    """Apply the policy precedence to the checks and return the decision."""
    by = {c["clause"]: c for c in checks}
    if "P-10" in by and by["P-10"]["status"] == "FAIL":
        return {"outcome": "MODIFIED", "primary_reason": "P-10",
                "blocking": [], "returns": ["P-10"], "approved_amount_usd": 0,
                "phase": None, "assessed": ["P-10"]}
    blocking = [c["clause"] for c in checks if c["status"] == "FAIL" and c.get("blocking")]
    blocking.sort(key=lambda cl: BLOCK_ORDER.index(cl) if cl in BLOCK_ORDER else 99)
    returns = [c["clause"] for c in checks if c["status"] == "FAIL" and not c.get("blocking")]
    if blocking:
        return {"outcome": "BLOCKED", "primary_reason": blocking[0],
                "blocking": blocking, "returns": returns, "approved_amount_usd": 0,
                "phase": None}
    if returns:
        primary = returns[0]
        phase = by[primary].get("phase_approval") if primary == "P-8" else None
        approved = int(phase["amount_usd"]) if phase else 0
        return {"outcome": "MODIFIED", "primary_reason": primary,
                "blocking": [], "returns": returns, "approved_amount_usd": approved,
                "phase": phase}
    return {"outcome": "ALLOWED", "primary_reason": None, "blocking": [], "returns": [],
            "approved_amount_usd": int(amount), "phase": None}


_MODIFIED_PREFIX = {
    "P-2": "Returned for one more quote.",
    "P-4": "Returned for a sole-source justification.",
    "P-8": "Modified — phase 1 approved.",
    "P-10": "Returned to the requester.",
    "P-9": "Returned for the Director's emergency note.",
}


def compose_short_answer(req: dict, checks: list[dict], decision: dict) -> str:
    """One-paragraph plain-language answer (2 sentences, no jargon)."""
    item = req.get("item", "the request")
    vname = (req.get("vendor") or {}).get("name") or (req.get("vendor") or {}).get("legal_name") or "the vendor"
    amount = int(req.get("amount_usd") or 0)
    by = {c["clause"]: c for c in checks}
    outcome = decision["outcome"]
    primary = decision["primary_reason"]

    if outcome == "BLOCKED":
        pc = by[primary]
        others = [by[cl] for cl in decision["blocking"] if cl != primary]
        s = f"Blocked. {item} from {vname} for {money(amount)} cannot proceed: {pc['short']}."
        if others:
            s += " It also fails " + "; ".join(f"{o['clause']}: {o['short']}" for o in others) + "."
        return s

    if outcome == "MODIFIED":
        pc = by[primary]
        prefix = _MODIFIED_PREFIX.get(primary, "Returned to the requester.")
        s = f"{prefix} {item} from {vname} for {money(amount)}: {pc['short']}."
        if pc.get("guidance"):
            s += " " + pc["guidance"]
        return s

    passes = [c["short"] for c in checks if c["status"] in ("PASS", "WAIVED") and not c.get("not_applicable")]
    if any(c["clause"] == "P-2" and c["status"] == "WAIVED" for c in checks):
        # the P-2 waiver and the P-9 clause say the same thing once
        passes = [c["short"] for c in checks if c["status"] in ("PASS", "WAIVED")
                  and not c.get("not_applicable") and c["clause"] != "P-9"]
    return (f"Allowed. {item} from {vname} for {money(amount)} passes every applicable check: "
            + "; ".join(passes) + ".")


def what_would_change(checks: list[dict], decision: dict) -> list[str]:
    if decision["outcome"] == "ALLOWED":
        return []
    out = []
    for c in checks:
        if c["status"] == "FAIL" and c.get("guidance"):
            out.append(c["guidance"])
    return out


def read_seconds(text_blobs: list[str]) -> int:
    """Reading time at 220 words/minute, rounded up, minimum 20 s."""
    words = sum(len(str(t).split()) for t in text_blobs)
    return max(20, int(round(words / 220.0 * 60.0 / 5.0)) * 5)
