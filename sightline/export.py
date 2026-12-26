"""Export: rebuild the audit record set from Meko alone.

Reads every decision conversation from the datapack (conversation_list →
conversation_get with messages) and compiles one record per decision with
``explain.compile_record``.  The resulting bundle is what the viewer and the
audit report are built from.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone

from . import settings as S
from .explain import compile_record

_TITLE_RE = re.compile(r"^PR-\d+ · ")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_conversations(meko, dp: str) -> tuple[list[dict], str | None]:
    out: list[dict] = []
    langfuse_project_id = None
    offset = 0
    while True:
        d = meko.call_tool("conversation_list", {"datapack_id": dp, "limit": 100, "offset": offset}).get("data") or {}
        langfuse_project_id = d.get("langfuse_project_id") or langfuse_project_id
        convs = d.get("conversations") or []
        out += convs
        if not d.get("has_more") or not convs:
            break
        offset += len(convs)
    return out, langfuse_project_id


def fetch_decision_conversations(meko, dp: str, min_messages: int | None = None) -> tuple[list[dict], str | None]:
    convs, project = list_conversations(meko, dp)
    targets = [c for c in convs if _TITLE_RE.match(c.get("title") or "") and c.get("agent_id") == S.OWNER_AGENT]
    targets.sort(key=lambda c: c.get("title", ""))
    full: list[dict] = []
    for c in targets:
        conv = None
        for attempt in range(4):
            r = meko.call_tool("conversation_get", {
                "conversation_id": c["id"], "agent_id": S.OWNER_AGENT,
                "include_messages": True, "limit": 200, "datapack_id": dp,
            })
            conv = r.get("data") or {}
            msgs = conv.get("messages") or []
            want = min_messages if min_messages is not None else (c.get("messages") or 0)
            if len(msgs) >= want:
                break
            time.sleep(3)
        full.append(conv)
    return full, project


def build_bundle(meko, dp: str | None = None) -> dict:
    dp = dp or S.DATAPACK_ID
    convs, project = fetch_decision_conversations(meko, dp)
    records = []
    errors = []
    for conv in convs:
        try:
            records.append(compile_record(conv, langfuse_project_id=project))
        except Exception as exc:  # incomplete conversation
            errors.append({"conversation_id": conv.get("id"), "title": conv.get("title"), "error": str(exc)})
    records.sort(key=lambda r: r["decision_id"])
    outcomes = {"ALLOWED": 0, "MODIFIED": 0, "BLOCKED": 0}
    for r in records:
        outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
    bundle = {
        "schema": "sightline.trace-bundle/1",
        "generated_at": _now(),
        "city": "City of Riversea",
        "period": "Q4 2026",
        "datapack_id": dp,
        "langfuse_project_id": project,
        "run_label": S.RUN_LABEL,
        "decisions": len(records),
        "outcomes": outcomes,
        "records": records,
        "errors": errors,
    }
    return bundle


def save_bundle(bundle: dict, path: str | None = None) -> str:
    path = path or os.path.join(S.EXPORT_DIR, "trace_bundle.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(bundle, fh, ensure_ascii=False, indent=1)
    return path


def load_bundle(path: str | None = None) -> dict:
    path = path or os.path.join(S.EXPORT_DIR, "trace_bundle.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)
