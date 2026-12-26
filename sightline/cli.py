#!/usr/bin/env python3
"""Sightline command line.

    python -m sightline.cli setup                 # name the datapack, upload the knowledge base
    python -m sightline.cli run [--ids PR-1041 ...]  # run the five-agent workflow through Meko
    python -m sightline.cli resume PR-1046        # resume an interrupted workflow from its trace
    python -m sightline.cli export                # rebuild records from Meko → export/trace_bundle.json
    python -m sightline.cli replay                # deterministic replay from recorded evidence
    python -m sightline.cli report                # audit report + Meko artifact (content hash)
    python -m sightline.cli status                # local run state
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time

from . import kb, settings as S
from .digest import sha256_hex
from .export import build_bundle, load_bundle, save_bundle
from .report import build_report, report_canonical_text, report_markdown
from .replay import replay_record
from .workflow import Workflow


def get_meko():
    sys.path.insert(0, S.REPO_DIR)
    from meko_client import MekoClient  # noqa: E402
    m = MekoClient()
    m.initialize()
    return m


# --------------------------------------------------------------------------- setup
def cmd_setup(args) -> None:
    m = get_meko()
    dp = args.datapack or S.DATAPACK_ID

    cv = m.call_tool("conversation_create", {
        "agent_id": S.LIBRARIAN_AGENT, "session_id": S.SETUP_SESSION,
        "title": "Sightline — knowledge base setup (policy + vendor register)",
        "metadata": json.dumps({"kind": "setup"}), "datapack_id": dp,
    })
    cid = cv["data"]["id"]
    print("setup conversation:", cid)

    r = m.call_tool("datapack_update", {
        "datapack_id": dp, "conversation_id": cid,
        "name": "Sightline — City of Riversea procurement audit",
        "description": "Sightline audit datapack: one Meko conversation per procurement decision (a full "
                       "multi-agent decision trace), decision memories used as precedents, and the "
                       "Purchasing Policy v3.2 + Vendor Register in the knowledge base.",
    })
    print("datapack_update:", r.get("ok"), json.dumps(r.get("data"), ensure_ascii=False)[:200])

    results = {}
    for fn, path in [("procurement_policy_v3.md", S.POLICY_FILE), ("vendor_register.md", S.VENDOR_FILE)]:
        up = kb.upload_document(m, cid, path, fn, dp)
        state = up.get("state") or kb.wait_indexed(m, cid, up["key"], dp)
        results[fn] = {"key": up["key"], "already_uploaded": up["already_uploaded"],
                       "state": state, "sha256": up["sha256"], "size": up["size"]}
        print(fn, "->", json.dumps(results[fn], ensure_ascii=False)[:260])

    # one seeded turn recording what was loaded (idempotent on re-run)
    m.call_tool("conversation_add_message", {
        "conversation_id": cid, "agent_id": S.LIBRARIAN_AGENT,
        "input": "Load the City of Riversea Purchasing and Delegation Policy (v3.2) and the Vendor Register "
                 "extract into this datapack's knowledge base.",
        "output": "Indexed procurement_policy_v3.md (clauses P-1 to P-10, appendices) and vendor_register.md "
                  "(14 vendors, including the CloudHarbor Inc debarment row). Both documents are searchable "
                  "through knowledgebase_search and context_search.",
        "reasoning": "Librarian: the policy and the Vendor Register are the two sources every later evidence "
                     "step cites, so they are stored in Meko's knowledge base where searches return chunk IDs "
                     "that can be cited in the trace.",
        "plan": ["Upload the Purchasing and Delegation Policy (procurement_policy_v3.md)",
                 "Upload the Vendor Register extract (vendor_register.md)",
                 "Wait until both documents are indexed"],
        "seed": f"{S.RUN_LABEL}:setup:kb:1",
        "metadata": json.dumps({"v": 1, "kind": "sightline.setup", "phase": "setup", "status": "ok",
                                "documents": results}, ensure_ascii=False),
        "datapack_id": dp,
    })
    print("setup turn recorded")


# --------------------------------------------------------------------------- run / resume
def cmd_run(args) -> None:
    m = get_meko()
    w = Workflow(m, datapack_id=args.datapack or S.DATAPACK_ID)
    ids = args.ids or sorted(w.requests)
    for did in ids:
        t0 = time.time()
        out = w.run(did)
        out["seconds"] = round(time.time() - t0, 1)
        print(json.dumps(out, ensure_ascii=False), flush=True)


def cmd_resume(args) -> None:
    m = get_meko()
    w = Workflow(m, datapack_id=args.datapack or S.DATAPACK_ID)
    out = w.resume(args.decision_id)
    print(json.dumps(out, ensure_ascii=False))


# --------------------------------------------------------------------------- export / replay / report
def cmd_export(args) -> None:
    m = get_meko()
    bundle = build_bundle(m, args.datapack or S.DATAPACK_ID)
    path = save_bundle(bundle)
    print(json.dumps({"saved": path, "decisions": bundle["decisions"], "outcomes": bundle["outcomes"],
                      "errors": bundle["errors"]}, ensure_ascii=False))


def cmd_replay(args) -> None:
    bundle = load_bundle()
    results = [replay_record(r) for r in bundle["records"]]
    matched = sum(1 for x in results if x["match"])
    print(json.dumps({"tested": len(results), "matched": matched,
                      "mismatches": [x for x in results if not x["match"]]}, ensure_ascii=False, indent=1))


def cmd_report(args) -> None:
    bundle = load_bundle()
    replays = [replay_record(r) for r in bundle["records"]]
    report = build_report(bundle, replays)
    text = report_canonical_text(report)
    sha = sha256_hex(text)
    print("report canonical sha256:", sha, "bytes:", len(text.encode("utf-8")))

    m = get_meko()
    dp = args.datapack or S.DATAPACK_ID
    cv = m.call_tool("conversation_create", {
        "agent_id": "sightline:auditor", "session_id": f"{S.RUN_LABEL}-report",
        "title": "Sightline — audit report artifact (generated from trace data)",
        "metadata": json.dumps({"kind": "report", "run": S.RUN_LABEL}), "datapack_id": dp,
    })
    cid = cv["data"]["id"]
    m.call_tool("conversation_add_message", {
        "conversation_id": cid, "agent_id": "sightline:auditor",
        "input": "Generate the audit report from the trace bundle and store it as a Meko artifact.",
        "output": f"Audit report: {report['decisions_reviewed']} decisions — ALLOWED {report['outcomes']['ALLOWED']}, "
                  f"MODIFIED {report['outcomes']['MODIFIED']}, BLOCKED {report['outcomes']['BLOCKED']}; replay "
                  f"{report['replay']['matched']}/{report['replay']['tested']} matched; artifact sha256 {sha}.",
        "reasoning": "Auditor: the report is compiled only from the Meko-derived records and stored as a "
                     "content-addressed artifact, so its SHA-256 can be re-computed by any reviewer.",
        "plan": ["Compile the audit report from the exported trace records",
                 "Store the report as a Meko artifact (content-addressed)",
                 "Publish the report hash in the bundle"],
        "seed": f"{S.RUN_LABEL}:report:json:1",
        "metadata": json.dumps({"v": 1, "kind": "sightline.report", "phase": "report", "status": "ok",
                                "sha256": sha}, ensure_ascii=False),
        "datapack_id": dp,
    })
    r = m.call_tool("artifact_put", {
        "filename": "sightline_audit_report.json",
        "content_base64": base64.b64encode(text.encode("utf-8")).decode(),
        "content_type": "application/json", "conversation_id": cid,
        "datapack_id": dp, "agent_id": "sightline:auditor",
    })
    if not r.get("ok"):
        raise RuntimeError(f"artifact_put failed: {r.get('data')}")
    art = r["data"]
    print("artifact:", json.dumps(art, ensure_ascii=False)[:300])
    if art.get("content_hash") != sha:
        raise RuntimeError(f"artifact hash mismatch: {art.get('content_hash')} != {sha}")

    bundle["replays"] = replays
    bundle["report"] = {"json_text": text, "sha256": sha, "artifact": art}
    save_bundle(bundle)

    md = report_markdown(report, bundle["records"], artifact_hash=sha)
    os.makedirs(S.EXPORT_DIR, exist_ok=True)
    with open(os.path.join(S.EXPORT_DIR, "audit_report.json"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(S.EXPORT_DIR, "audit_report.md"), "w", encoding="utf-8") as fh:
        fh.write(md)
    print("saved bundle + audit_report.json/.md to", S.EXPORT_DIR)


def cmd_status(args) -> None:
    sd = S.STATE_DIR
    for name in ("conversations.json", "outcomes.json", "ledger.json"):
        p = os.path.join(sd, name)
        if not os.path.exists(p):
            print(name, "— (missing)")
            continue
        d = json.load(open(p, encoding="utf-8"))
        if name == "conversations.json":
            print("conversations:", len(d), "| complete:", sum(1 for v in d.values() if v.get("status") == "complete"),
                  "| failed:", sum(1 for v in d.values() if v.get("status") == "failed"))
        elif name == "outcomes.json":
            print("outcomes:", json.dumps(d, ensure_ascii=False))
        else:
            print("ledger remaining:", json.dumps(d.get("remaining"), ensure_ascii=False))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="sightline")
    ap.add_argument("--datapack", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="name the datapack and upload the knowledge base")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("run", help="run the workflow for one or more decisions")
    s.add_argument("--ids", nargs="*", default=None)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("resume", help="resume an interrupted workflow from its Meko trace")
    s.add_argument("decision_id")
    s.set_defaults(func=cmd_resume)

    s = sub.add_parser("export", help="rebuild records from Meko into export/trace_bundle.json")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("replay", help="deterministic replay from recorded evidence")
    s.set_defaults(func=cmd_replay)

    s = sub.add_parser("report", help="build the audit report and store it as a Meko artifact")
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("status", help="show local run state")
    s.set_defaults(func=cmd_status)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
