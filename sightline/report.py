"""Audit report generated from the trace bundle (the Meko-derived records)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from .digest import canonical_json
from .policy import money


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_report(bundle: dict, replays: list[dict]) -> dict:
    recs = bundle["records"]
    outcomes = Counter(r["outcome"] for r in recs)

    # clause statistics
    clause_rows: dict[str, dict] = {}
    for r in recs:
        for c in r["checks"]:
            row = clause_rows.setdefault(c["clause"], {
                "clause": c["clause"], "title": c["title"],
                "assessed": 0, "failed": 0, "waived": 0, "failed_in": [],
            })
            if c.get("not_applicable"):
                continue
            row["assessed"] += 1
            if c["status"] == "FAIL":
                row["failed"] += 1
                row["failed_in"].append(r["decision_id"])
            elif c["status"] == "WAIVED":
                row["waived"] += 1
    clause_stats = sorted(clause_rows.values(), key=lambda x: int(x["clause"].split("-")[1]))

    # evidence ledger
    kind_count = Counter()
    unique_chunks = set()
    unique_memory_ids = set()
    for r in recs:
        for e in r["evidence"]:
            kind_count[e["kind"]] += 1
            if e.get("source", {}).get("chunk_id"):
                unique_chunks.add(e["source"]["chunk_id"])
            if e["kind"] == "memory" and e.get("source", {}).get("memory_id"):
                unique_memory_ids.add(e["source"]["memory_id"])

    # precedents
    links = []
    for r in recs:
        for p in r.get("precedents") or []:
            links.append({"decision_id": r["decision_id"], "precedent_decision_id": p.get("decision_id"),
                          "precedent_outcome": p.get("outcome"), "memory_id": p.get("memory_id"),
                          "score": round(p["score"], 3) if isinstance(p.get("score"), (int, float)) else None})

    # funds
    commits = []
    cc_state: dict[str, dict] = {}
    for r in recs:  # records are ordered by decision id = chronological
        b = r.get("budget") or {}
        cc = r.get("cost_centre")
        if b.get("skipped") or b.get("remaining_before") is None:
            continue
        st = cc_state.setdefault(cc, {"code": cc, "name": r.get("cost_centre_name"),
                                      "start_remaining": b.get("remaining_before"),
                                      "committed": 0, "end_remaining": b.get("remaining_before")})
        st["end_remaining"] = b.get("remaining_after")
        if b.get("commit"):
            st["committed"] += int(b["commit"])
            commits.append({"decision_id": r["decision_id"], "cost_centre": cc,
                            "amount_usd": int(b["commit"]), "outcome": r["outcome"]})
    funds = {
        "committed_total_usd": sum(c["amount_usd"] for c in commits),
        "commits": commits,
        "cost_centres": sorted(cc_state.values(), key=lambda x: x["code"]),
    }

    # resume
    resume_rows = []
    for r in recs:
        if r.get("resume"):
            rv = r["resume"]
            resume_rows.append({"decision_id": r["decision_id"], "failed_at": rv.get("failed_at"),
                                "error": rv.get("error", {}).get("message"),
                                "resumed": rv.get("resumed"), "steps_not_repeated": rv.get("steps_not_repeated"),
                                "outcome": r["outcome"]})

    # Meko usage from the recorded turns
    tool_calls = Counter()
    turns = 0
    for r in recs:
        for t in r["trail"]:
            turns += 1
            for tc in t.get("tool_calls") or []:
                tool_calls[tc.get("tool")] += 1
    meko_usage = {
        "conversations": len(recs),
        "turns": turns,
        "memory_records_added": sum(1 for r in recs if r.get("memory")),
        "knowledge_documents": 2,
        "knowledge_chunks_cited": len(unique_chunks),
        "memory_precedents_cited": len(unique_memory_ids),
        "tool_calls": dict(sorted(tool_calls.items())),
    }

    report = {
        "schema": "sightline.audit-report/1",
        "title": "Sightline audit report — City of Riversea procurement pre-screening",
        "generated_at": _now(),
        "period": bundle.get("period"),
        "scope": "City of Riversea · Department of General Services · purchase requests PR-1041 to PR-1060, "
                 "1–22 December 2026",
        "datapack_id": bundle.get("datapack_id"),
        "decisions_reviewed": len(recs),
        "outcomes": {k: outcomes.get(k, 0) for k in ("ALLOWED", "MODIFIED", "BLOCKED")},
        "decision_index": [
            {"decision_id": r["decision_id"], "outcome": r["outcome"], "primary_reason": r["primary_reason"],
             "amount_usd": r["amount_usd"], "cost_centre": r["cost_centre"], "title": r["title"],
             "digest": r["digest"]}
            for r in recs
        ],
        "clause_statistics": clause_stats,
        "evidence_ledger": {"items_by_kind": dict(sorted(kind_count.items())),
                            "unique_knowledge_chunks": len(unique_chunks),
                            "unique_memory_records": len(unique_memory_ids)},
        "precedents": {"decisions_with_precedent": sum(1 for r in recs if r.get("precedents")),
                       "links": links},
        "funds": funds,
        "interrupted": {"resumed_workflows": resume_rows,
                        "failed_without_resume": [r["decision_id"] for r in recs
                                                   if r.get("resume") and not r["resume"].get("resumed")]},
        "replay": {"tested": len(replays), "matched": sum(1 for x in replays if x["match"])},
        "integrity": {
            "algorithm": "SHA-256 over canonical JSON (sorted keys, no whitespace, UTF-8)",
            "decision_digests": {r["decision_id"]: r["digest"] for r in recs},
            "report_json_sha256": None,  # filled when the artifact is uploaded
        },
        "meko_usage": meko_usage,
        "two_minute_walkthrough": [
            "1. Pick PR-1042: read 'The short answer' (2 sentences) — why it was blocked.",
            "2. Under 'What the agent checked', read the five clause checks and the source each rests on.",
            "3. Click [E1]…[E6] to see the exact Meko knowledge-base chunk, the Vendor Register row and the ledger quote.",
            "4. Under 'How the work moved', see the six turns written by the five agent roles in one Meko conversation.",
            "5. Open 'Raw trace' for the same turns as stored by Meko (input, output, reasoning, plan, metadata).",
            "6. Press 'Verify' — the browser re-hashes the record and compares it with its SHA-256 digest.",
            "7. See PR-1046 for a run interrupted at the Evidence step and resumed from its trace without repeating intake.",
        ],
    }
    return report


def report_canonical_text(report: dict) -> str:
    return canonical_json(report)


def report_markdown(report: dict, records: list[dict], artifact_hash: str | None = None) -> str:
    lines: list[str] = []
    A = lines.append
    A(f"# {report['title']}")
    A("")
    A(f"Generated {report['generated_at']} from the Meko trace bundle · datapack `{report['datapack_id']}`")
    A("")
    A(f"**Scope** — {report['scope']}")
    A("")
    o = report["outcomes"]
    A(f"**Decisions reviewed** — {report['decisions_reviewed']} · ALLOWED {o['ALLOWED']} · MODIFIED {o['MODIFIED']} · BLOCKED {o['BLOCKED']}")
    A("")
    A("## 1. Decision index")
    A("")
    A("| ID | Items | Vendor | Amount | CC | Outcome | Primary reason |")
    A("| --- | --- | --- | ---: | --- | --- | --- |")
    for r in records:
        A(f"| {r['decision_id']} | {r['item']} | {r['vendor']} | {money(r['amount_usd'])} | {r['cost_centre']} | "
          f"**{r['outcome']}** | {r['primary_reason'] or '—'} |")
    A("")
    A("## 2. Clause statistics")
    A("")
    A("| Clause | Title | Assessed | Failed | Failed in |")
    A("| --- | --- | ---: | ---: | --- |")
    for c in report["clause_statistics"]:
        A(f"| {c['clause']} | {c['title']} | {c['assessed']} | {c['failed']} | {', '.join(c['failed_in']) or '—'} |")
    A("")
    A("## 3. Evidence ledger")
    A("")
    ev = report["evidence_ledger"]
    A(f"- Evidence items cited across {report['decisions_reviewed']} decisions: " +
      ", ".join(f"{k} {v}" for k, v in ev["items_by_kind"].items()))
    A(f"- Unique Meko knowledge-base chunks cited: {ev['unique_knowledge_chunks']}")
    A(f"- Unique Meko memory records cited: {ev['unique_memory_records']}")
    A("")
    A("## 4. Shared-memory precedents")
    A("")
    if report["precedents"]["links"]:
        for l in report["precedents"]["links"]:
            A(f"- {l['decision_id']} cited {l['precedent_decision_id']} ({l['precedent_outcome']}) via memory `{l['memory_id']}` (score {l['score']})")
    else:
        A("- No precedent was retrieved in this run.")
    A("")
    A("## 5. Funds committed")
    A("")
    A(f"- Total committed by Sightline approvals: **{money(report['funds']['committed_total_usd'])}**")
    A("")
    A("| Cost centre | Name | Remaining at the start | Committed | Remaining at the end |")
    A("| --- | --- | ---: | ---: | ---: |")
    for c in report["funds"]["cost_centres"]:
        A(f"| {c['code']} | {c['name']} | {money(c['start_remaining'])} | {money(c['committed'])} | {money(c['end_remaining'])} |")
    A("")
    A("## 6. Interrupted workflow and resume")
    A("")
    if report["interrupted"]["resumed_workflows"]:
        for x in report["interrupted"]["resumed_workflows"]:
            A(f"- {x['decision_id']} — failed at **{x['failed_at']}** ({x['error']}); resumed from the checkpoint in the same "
              f"conversation; steps not repeated: {', '.join(x['steps_not_repeated'] or [])}; final outcome {x['outcome']}.")
    else:
        A("- No workflow was interrupted in this run.")
    A("")
    A("## 7. Replay")
    A("")
    A(f"- Deterministic replay from recorded evidence: **{report['replay']['matched']} / {report['replay']['tested']}** decisions reproduced the recorded outcome and clause statuses.")
    A("")
    A("## 8. Integrity")
    A("")
    A(f"- Algorithm: {report['integrity']['algorithm']}")
    A("- Per-decision digests:")
    for did, dg in report["integrity"]["decision_digests"].items():
        A(f"  - {did}: `{dg}`")
    A(f"- This report's own JSON SHA-256 (Meko artifact content hash): `{artifact_hash or report['integrity']['report_json_sha256']}`")
    A("")
    A("## 9. Meko usage")
    A("")
    u = report["meko_usage"]
    A(f"- Decision conversations (one trace each): {u['conversations']}")
    A(f"- Turns written with conversation_add_message: {u['turns']}")
    A(f"- Decision memories written with memory_add: {u['memory_records_added']}")
    A(f"- Knowledge documents: {u['knowledge_documents']} · unique chunks cited: {u['knowledge_chunks_cited']}")
    A(f"- Tool calls recorded in turn metadata: " + ", ".join(f"{k} {v}" for k, v in u["tool_calls"].items()))
    A("")
    return "\n".join(lines) + "\n"
