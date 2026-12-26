#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure the audit-record pipeline on the real run (reads Meko + the bundle).

Outputs bench/results.json.  Numbers are measured, not estimated:
  * compile_record() over the 20 Meko conversations (fetched live with MEKO_API_KEY)
  * canonical-JSON + SHA-256 digest time and tamper detection
  * replay time over the 20 records
  * tool-call latencies recorded in the turn metadata during the run
  * sizes: record, bundle, single.html (raw + gzip)
  * the 2-minute promise: read_seconds of each why card
"""
from __future__ import annotations

import gzip
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from sightline import settings as S  # noqa: E402
from sightline.digest import canonical_json, record_digest, sha256_hex  # noqa: E402
from sightline.explain import compile_record  # noqa: E402
from sightline.export import fetch_decision_conversations  # noqa: E402
from sightline.replay import replay_record  # noqa: E402


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, int(round((p / 100.0) * (len(values) - 1)))))
    return round(values[k], 3)


def main():
    bundle_path = os.path.join(REPO, "export", "trace_bundle.json")
    with open(bundle_path, encoding="utf-8") as fh:
        bundle = json.load(fh)
    records = bundle["records"]

    out = {"generated_at": bundle["generated_at"], "decisions": len(records)}

    # ---- 1. compile from Meko conversations (live) -------------------------
    try:
        sys.path.insert(0, REPO)
        from meko_client import MekoClient
        m = MekoClient()
        m.initialize()
        convs, project = fetch_decision_conversations(m, S.DATAPACK_ID)
        times = []
        for conv in convs:
            t0 = time.perf_counter()
            compile_record(conv, langfuse_project_id=project)
            times.append((time.perf_counter() - t0) * 1000.0)
        out["compile_from_meko"] = {
            "conversations": len(convs),
            "total_ms": round(sum(times), 2),
            "mean_ms": round(statistics.mean(times), 2) if times else None,
            "p50_ms": pct(times, 50), "p95_ms": pct(times, 95), "max_ms": max(times) if times else None,
        }
    except Exception as exc:  # no live key in this environment
        out["compile_from_meko"] = {"error": str(exc)[:200]}

    # ---- 2. digest + verify speed ------------------------------------------
    t0 = time.perf_counter()
    for r in records:
        record_digest(r)
    digest_ms = (time.perf_counter() - t0) * 1000
    n_iter = 200
    t0 = time.perf_counter()
    for _ in range(n_iter):
        for r in records:
            record_digest(r)
    per_verify_ms = (time.perf_counter() - t0) * 1000 / (n_iter * len(records))
    # tamper detection: flip one character in each record's short answer
    detected = 0
    for r in records:
        mod = dict(r)
        s = mod["short_answer"]
        mod["short_answer"] = (s[0].lower() if s[0].isupper() else s[0].upper()) + s[1:]
        if record_digest(mod) != r["digest"]:
            detected += 1
    out["digest"] = {
        "all_records_ms": round(digest_ms, 3),
        "per_record_verify_ms": round(per_verify_ms, 4),
        "tamper_1char_detected": f"{detected}/{len(records)}",
    }

    # ---- 3. replay ---------------------------------------------------------
    t0 = time.perf_counter()
    reps = [replay_record(r) for r in records]
    replay_ms = (time.perf_counter() - t0) * 1000
    out["replay"] = {"tested": len(reps), "matched": sum(1 for x in reps if x["match"]),
                     "total_ms": round(replay_ms, 2)}

    # ---- 4. tool-call latencies recorded in the turns ----------------------
    by_tool: dict[str, list[float]] = {}
    for r in records:
        for t in r["trail"]:
            for tc in t.get("tool_calls") or []:
                by_tool.setdefault(tc.get("tool", "?"), []).append(float(tc.get("ms") or 0))
    out["tool_latency_ms"] = {
        k: {"n": len(v), "p50": pct(v, 50), "p95": pct(v, 95), "max": round(max(v), 1)}
        for k, v in sorted(by_tool.items())
    }

    # ---- 5. sizes ----------------------------------------------------------
    rec_bytes = [len(canonical_json(r).encode("utf-8")) for r in records]
    single = os.path.join(REPO, "single.html")
    single_raw = os.path.getsize(single) if os.path.exists(single) else None
    single_gz = None
    if single_raw:
        with open(single, "rb") as fh:
            single_gz = len(gzip.compress(fh.read(), 9))
    ev_per = [len(r["evidence"]) for r in records]
    checks_total = sum(len(r["checks"]) for r in records)
    checks_with_ref = sum(1 for r in records for c in r["checks"] if c.get("evidence"))
    out["sizes"] = {
        "record_canonical_bytes_p50": int(statistics.median(rec_bytes)),
        "record_canonical_bytes_max": max(rec_bytes),
        "bundle_bytes": os.path.getsize(bundle_path),
        "single_html_bytes": single_raw,
        "single_html_gzip_bytes": single_gz,
    }
    out["evidence"] = {
        "items_per_decision_mean": round(statistics.mean(ev_per), 1),
        "items_per_decision_max": max(ev_per),
        "checks_total": checks_total,
        "checks_citing_evidence": checks_with_ref,
        "citation_coverage": f"{checks_with_ref}/{checks_total}",
    }

    # ---- 6. the 2-minute promise -------------------------------------------
    rs = [r["read_seconds"] for r in records]
    words = [len(r["short_answer"].split()) for r in records]
    out["two_minute_promise"] = {
        "read_seconds_min": min(rs), "read_seconds_mean": round(statistics.mean(rs), 1),
        "read_seconds_max": max(rs),
        "short_answer_words_mean": round(statistics.mean(words), 1),
        "decisions_under_120s": sum(1 for x in rs if x < 120),
    }

    # ---- 7. turn latency recorded by the agents ----------------------------
    dur = [t.get("duration_ms") or 0 for r in records for t in r["trail"]]
    out["turn_duration_ms"] = {"n": len(dur), "p50": pct(dur, 50), "p95": pct(dur, 95)}

    os.makedirs(HERE, exist_ok=True)
    with open(os.path.join(HERE, "results.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
