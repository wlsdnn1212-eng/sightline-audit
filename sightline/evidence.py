"""Turn Meko retrieval results into a citable evidence bundle.

Every item in the bundle gets a stable reference (E1, E2, …) that the checks and
the viewer cite.  Nothing here is invented: quotes come from the Meko
knowledge-base chunks (policy clauses, Vendor Register row) or from memory and
conversation hits returned by context_search.
"""

from __future__ import annotations

import re
from typing import Any

from .policy import CLAUSE_TITLES

_CLAUSE_ORDER = [f"P-{i}" for i in range(1, 11)]


def clause_of(chunk_text: str) -> str | None:
    """Return 'P-3' / 'APPENDIX_A' / 'VENDOR_REGISTER' / 'INTRO' for a Meko chunk."""
    first = (chunk_text or "").split("\n", 1)[0].strip()
    if ">" in first:
        tail = first.split(">", 1)[1].strip()
        m = re.match(r"(P-\d+)\b", tail)
        if m:
            return m.group(1)
        if tail.lower().startswith("appendix a"):
            return "APPENDIX_A"
        if tail.lower().startswith("appendix b"):
            return "APPENDIX_B"
        return None
    low = first.lower()
    if "vendor register" in low:
        return "VENDOR_REGISTER"
    if "purchasing and delegation policy" in low:
        return "INTRO"
    return None


def section_title(chunk_text: str) -> str:
    first = (chunk_text or "").split("\n", 1)[0].strip()
    if ">" in first:
        return first.split(">", 1)[1].strip()
    return first.replace("Section: ", "").strip()


def _parse_vendor_lines(chunk_text: str) -> list[dict]:
    rows = []
    for line in (chunk_text or "").splitlines():
        if not line.strip().startswith("Vendor ID:"):
            continue
        row: dict[str, str] = {"row_text": line.strip()}
        for part in line.strip().split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                row[k.strip().lower().replace(" ", "_")] = v.strip()
        rows.append(row)
    return rows


def parse_vendor_row(vendor_chunks: list[dict], vendor_name: str) -> dict | None:
    """Find the Vendor Register row for vendor_name inside the retrieved chunks."""
    target = (vendor_name or "").strip().lower()
    for ch in vendor_chunks:
        text = ch.get("chunk_text", "")
        if "Vendor Register" not in text and "Vendor ID:" not in text:
            continue
        for row in _parse_vendor_lines(text):
            legal = (row.get("legal_name") or "").strip().lower()
            if legal and (legal == target or target in legal or legal in target):
                status = row.get("status", "")
                m = re.search(r"DEBARRED\s+until\s+(\d{4}-\d{2}-\d{2})", status, re.IGNORECASE)
                out = {
                    "found": True,
                    "vendor_id": row.get("vendor_id", ""),
                    "legal_name": row.get("legal_name", vendor_name),
                    "category": row.get("category", ""),
                    "status": status,
                    "notes": row.get("notes", ""),
                    "debarred": bool(m) or "debarred" in status.lower(),
                    "debarred_until": m.group(1) if m else None,
                    "row_text": row["row_text"],
                    "chunk_id": ch.get("id"),
                    "document_id": ch.get("document_id"),
                    "distance": ch.get("distance"),
                    "match_type": ch.get("match_type"),
                }
                return out
    return None


def _memory_hit_fields(h: dict) -> tuple[str, str, str]:
    md = h.get("metadata") or {}
    if isinstance(md, str):
        try:
            import json as _json
            md = _json.loads(md)
        except Exception:
            md = {}
    did = md.get("decision_id") or ""
    outcome = md.get("outcome") or ""
    text = h.get("memory") or h.get("text") or h.get("content") or ""
    return did, outcome, text


def _conv_hit_text(h: dict) -> str:
    for k in ("content", "text", "chunk_text", "snippet", "memory"):
        if h.get(k):
            return str(h[k])
    return str(h)


def build_evidence(policy_chunks: list[dict], vendor_chunks: list[dict],
                   ctx_results: dict, vendor_name: str,
                   current_decision_id: str | None = None) -> dict:
    """Assemble clauses, vendor row, precedents and the numbered evidence list."""
    clauses: dict[str, dict] = {}
    appendix: dict[str, dict] = {}
    for ch in policy_chunks or []:
        code = clause_of(ch.get("chunk_text", ""))
        if not code:
            continue
        item = {
            "clause": code,
            "title": section_title(ch.get("chunk_text", "")),
            "text": ch.get("chunk_text", ""),
            "chunk_id": ch.get("id"),
            "document_id": ch.get("document_id"),
            "distance": ch.get("distance"),
            "match_type": ch.get("match_type"),
        }
        if code.startswith("P-") and code not in clauses:
            clauses[code] = item
        elif code in ("APPENDIX_A", "APPENDIX_B") and code not in appendix:
            appendix[code] = item

    vendor_row = parse_vendor_row(vendor_chunks or [], vendor_name)

    mem_hits = ((ctx_results or {}).get("memory") or [])
    precedents: list[dict] = []
    auto_notes: list[dict] = []
    for h in mem_hits:
        did, outcome, text = _memory_hit_fields(h)
        if did and did == current_decision_id:
            continue  # a fact Meko auto-extracted from this very conversation
        if did:
            precedents.append({
                "memory_id": h.get("id"),
                "decision_id": did,
                "outcome": outcome,
                "text": text,
                "score": h.get("score"),
                "agent_id": h.get("agent_id"),
                "created_at": h.get("created_at"),
            })
        elif text:
            # Meko auto-extracts durable facts from saved conversation turns;
            # keep them as notes, not as decision precedents.
            auto_notes.append({"memory_id": h.get("id"), "text": text, "score": h.get("score")})
    precedents = precedents[:3]
    auto_notes = auto_notes[:2]

    conv = (ctx_results or {}).get("conversation") or {}
    conv_hits = []
    for h in (conv.get("hits") or [])[:2]:
        if isinstance(h, dict):
            conv_hits.append({
                "conversation_id": h.get("conversation_id") or h.get("id") or h.get("session_id"),
                "score": h.get("score") or h.get("similarity"),
                "text": _conv_hit_text(h),
            })

    evidence: list[dict] = []
    n = 0

    def add(entry: dict) -> str:
        nonlocal n
        n += 1
        ref = f"E{n}"
        entry["ref"] = ref
        evidence.append(entry)
        return ref

    clause_ref: dict[str, str] = {}
    for code in _CLAUSE_ORDER:
        if code in clauses:
            c = clauses[code]
            clause_ref[code] = add({
                "kind": "policy_clause",
                "clause": code,
                "title": f"Policy {c['title']}",
                "quote": c["text"],
                "source": {
                    "system": "meko.knowledgebase",
                    "document_id": c["document_id"],
                    "chunk_id": c["chunk_id"],
                    "match_type": c["match_type"],
                    "distance": round(c["distance"], 4) if isinstance(c["distance"], (int, float)) else None,
                    "document": "procurement_policy_v3.md",
                },
            })
    for code in ("APPENDIX_A", "APPENDIX_B"):
        if code in appendix:
            c = appendix[code]
            add({
                "kind": "policy_appendix",
                "clause": code,
                "title": c["title"],
                "quote": c["text"],
                "source": {
                    "system": "meko.knowledgebase",
                    "document_id": c["document_id"],
                    "chunk_id": c["chunk_id"],
                    "match_type": c["match_type"],
                    "distance": round(c["distance"], 4) if isinstance(c["distance"], (int, float)) else None,
                    "document": "procurement_policy_v3.md",
                },
            })

    vendor_ref = None
    if vendor_row:
        vendor_ref = add({
            "kind": "vendor_register",
            "clause": "P-5",
            "title": f"Vendor Register — {vendor_row['legal_name']} ({vendor_row['vendor_id']})",
            "quote": vendor_row["row_text"],
            "source": {
                "system": "meko.knowledgebase",
                "document_id": vendor_row.get("document_id"),
                "chunk_id": vendor_row.get("chunk_id"),
                "match_type": vendor_row.get("match_type"),
                "distance": round(vendor_row["distance"], 4) if isinstance(vendor_row.get("distance"), (int, float)) else None,
                "document": "vendor_register.md",
            },
        })
    else:
        vendor_ref = add({
            "kind": "vendor_register",
            "clause": "P-5",
            "title": f"Vendor Register — no row for {vendor_name}",
            "quote": f'No Vendor Register row matches "{vendor_name}". The register states: "A vendor not listed in this register has not been verified and its request cannot pass vendor checks."',
            "source": {"system": "meko.knowledgebase", "document": "vendor_register.md",
                       "document_id": (vendor_chunks[0].get("document_id") if vendor_chunks else None),
                       "chunk_id": (vendor_chunks[0].get("id") if vendor_chunks else None)},
        })

    precedent_refs: list[str] = []
    for p in precedents:
        ref = add({
            "kind": "memory",
            "title": f"Shared memory · {p['decision_id'] or 'unlabelled'} · {p['outcome'] or 'decision'}",
            "quote": p["text"],
            "source": {
                "system": "meko.memory",
                "memory_id": p["memory_id"],
                "score": round(p["score"], 4) if isinstance(p.get("score"), (int, float)) else None,
                "decision_id": p["decision_id"],
                "outcome": p["outcome"],
            },
        })
        p["ref"] = ref
        precedent_refs.append(ref)

    for ch in conv_hits:
        add({
            "kind": "conversation",
            "title": f"Related Meko conversation {ch['conversation_id'] or ''}".strip(),
            "quote": ch["text"][:600],
            "source": {
                "system": "meko.conversation",
                "conversation_id": ch["conversation_id"],
                "score": round(ch["score"], 4) if isinstance(ch.get("score"), (int, float)) else None,
            },
        })

    return {
        "clauses": clauses,
        "appendix": appendix,
        "clause_ref": clause_ref,
        "vendor_row": vendor_row,
        "vendor_ref": vendor_ref,
        "precedents": precedents,
        "precedent_refs": precedent_refs,
        "auto_memories": auto_notes,
        "conversation_hits": conv_hits,
        "evidence": evidence,
        "next_ref": f"E{n + 1}",
    }


def attach_refs(checks: list[dict], clause_ref: dict[str, str], vendor_ref: str | None,
                extra: dict[str, list[str]] | None = None) -> None:
    """Give each check the evidence refs it rests on (in place)."""
    extra = extra or {}
    for c in checks:
        refs: list[str] = []
        clause = c["clause"]
        if clause in clause_ref:
            refs.append(clause_ref[clause])
        if clause == "P-4" and "P-2" in clause_ref:
            refs.append(clause_ref["P-2"])
        if clause == "P-5" and vendor_ref:
            refs.append(vendor_ref)
        if clause == "P-9" and "P-2" in clause_ref:
            refs.append(clause_ref["P-2"])
        if clause in extra:
            for r in extra[clause]:
                if r and r not in refs:
                    refs.append(r)
        c["evidence"] = refs
