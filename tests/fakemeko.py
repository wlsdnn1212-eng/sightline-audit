"""In-memory stand-in for the Meko MCP server, shaped like the real responses.

Used by the unit tests so that ``Workflow`` (conversation_create →
conversation_add_message → knowledgebase_search → context_search → memory_add →
conversation_get) can be exercised end to end without a network call.
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from sightline import settings as S  # noqa: E402


class FakeError(Exception):
    pass


def _policy_chunks() -> list[dict]:
    with open(S.POLICY_FILE, encoding="utf-8") as fh:
        txt = fh.read()
    parts = re.split(r"\n(?=## )", txt)
    chunks = []
    for i, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        lines = part.splitlines()
        if lines[0].startswith("## "):
            heading = lines[0][3:].strip()
            body = "\n".join(lines[1:]).strip()
            if heading.startswith("Appendix"):
                head = f"Section: City of Riversea — Purchasing and Delegation Policy > {heading}"
            else:
                head = f"Section: City of Riversea — Purchasing and Delegation Policy > {heading}"
        elif lines[0].startswith("# "):
            head = "Section: City of Riversea — Purchasing and Delegation Policy"
            body = "\n".join(lines[1:]).strip()
        else:
            continue
        chunks.append({
            "id": str(uuid.UUID(int=i + 1)),
            "chunk_text": head + "\n\n" + body,
            "document_id": "doc-policy",
            "distance": 0.40 + 0.01 * i,
            "match_type": "hybrid",
        })
    return chunks


def _vendor_chunk() -> dict:
    with open(S.VENDOR_FILE, encoding="utf-8") as fh:
        txt = fh.read()
    lines = []
    for line in txt.splitlines():
        if line.strip().startswith("| V-"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            vid, legal, cat, status, notes = cells[:5]
            lines.append(f"Vendor ID: {vid}; Legal name: {legal}; Category: {cat}; Status: {status}; Notes: {notes}")
    text = ("Section: City of Riversea — Vendor Register (extract)\n\n"
            "Maintained by the Procurement Office · updated 1 December 2026.\n\n" + "\n".join(lines))
    return {"id": str(uuid.uuid4()), "chunk_text": text, "document_id": "doc-vendor",
            "distance": 0.30, "match_type": "hybrid"}


class FakeMeko:
    def __init__(self):
        self.conversations: dict[str, dict] = {}
        self.sessions: dict[str, str] = {}
        self.seed_map: dict[str, str] = {}
        self.memories: list[dict] = []
        self.policy_chunks = _policy_chunks()
        self.vendor_chunk = _vendor_chunk()
        self._tick = 0
        self._clock = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)

    def _now(self) -> str:
        self._tick += 1
        return (self._clock + timedelta(seconds=self._tick)).isoformat()

    # ------------------------------------------------------------------ tools
    def call_tool(self, name: str, arguments: dict) -> dict:
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            raise ValueError(f"FakeMeko: unknown tool {name}")
        try:
            return {"ok": True, "data": fn(arguments or {})}
        except FakeError as exc:
            return {"ok": False, "data": {"error": str(exc)}}

    def t_conversation_create(self, a):
        sid = a.get("session_id") or ""
        cid = self.sessions.get(sid) if sid else None
        meta = json.loads(a.get("metadata") or "{}")
        if cid and cid in self.conversations:
            conv = self.conversations[cid]
            conv["title"] = a.get("title") or conv["title"]
            conv["metadata"] = meta
            return {"id": cid, "agent_id": conv["agent_id"], "title": conv["title"], "metadata": meta}
        cid = uuid.uuid4().hex
        self.conversations[cid] = {
            "id": cid, "agent_id": a.get("agent_id"), "title": a.get("title"), "metadata": meta,
            "run_id": a.get("run_id"), "created_at": self._now(), "updated_at": self._now(),
            "messages": [], "langfuse_project_id": "proj-test",
        }
        if sid:
            self.sessions[sid] = cid
        return {"id": cid, "agent_id": a.get("agent_id"), "title": a.get("title"), "metadata": meta}

    def t_conversation_add_message(self, a):
        cid = a.get("conversation_id")
        if cid not in self.conversations:
            raise FakeError("not_found")
        conv = self.conversations[cid]
        if a.get("agent_id") != conv["agent_id"]:
            raise FakeError("agent_id_mismatch")
        seed = a.get("seed")
        if seed and seed in self.seed_map:
            return {"status": "accepted", "message_id": self.seed_map[seed], "conversation_id": cid}
        mid = uuid.uuid4().hex
        if seed:
            self.seed_map[seed] = mid
        ts = self._now()
        conv["messages"].append({
            "message_id": mid, "conversation_id": cid,
            "input": a.get("input"), "output": a.get("output"),
            "reasoning": a.get("reasoning"), "plan": a.get("plan") or [],
            "metadata": json.loads(a.get("metadata") or "{}"),
            "created_at": ts,
        })
        conv["updated_at"] = ts
        return {"status": "accepted", "message_id": mid, "conversation_id": cid}

    def t_conversation_get(self, a):
        cid = a.get("conversation_id")
        if cid not in self.conversations:
            raise FakeError("not_found")
        conv = dict(self.conversations[cid])
        if a.get("agent_id") and a["agent_id"] != conv["agent_id"]:
            raise FakeError("not_found")
        msgs = list(conv.pop("messages"))
        out = dict(conv)
        out["message_count"] = len(msgs)
        out["messages"] = msgs if a.get("include_messages") else []
        return out

    def t_conversation_list(self, a):
        convs = []
        for c in self.conversations.values():
            convs.append({"id": c["id"], "agent_id": c["agent_id"], "title": c["title"],
                          "messages": len(c["messages"])})
        return {"conversations": convs, "has_more": False, "langfuse_project_id": "proj-test"}

    def t_conversation_update(self, a):
        cid = a.get("conversation_id")
        if cid in self.conversations and a.get("metadata"):
            try:
                self.conversations[cid]["metadata"] = json.loads(a["metadata"])
            except Exception:
                pass
        return {"ok": True}

    def t_conversation_delete(self, a):
        self.conversations.pop(a.get("conversation_id"), None)
        return {"status": "deleted"}

    def t_knowledgebase_search(self, a):
        q = (a.get("query") or "").lower()
        if "vendor register" in q:
            return {"results": [self.vendor_chunk], "count": 1}
        return {"results": list(self.policy_chunks), "count": len(self.policy_chunks)}

    def t_context_search(self, a):
        hits = []
        for m in reversed(self.memories[-5:]):
            hits.append({"id": m["id"], "memory": m["memory"], "metadata": m["metadata"],
                         "score": 0.55, "agent_id": m["agent_id"]})
        return {"results": {"knowledge_base": [], "memory": hits,
                            "conversation": {"hits": [], "thread": []}},
                "match_quality": "low", "agent_hint": ""}

    def t_memory_add(self, a):
        mid = str(uuid.uuid4())
        self.memories.append({
            "id": mid, "memory": a.get("text"), "agent_id": a.get("agent_id"),
            "metadata": json.loads(a.get("metadata") or "{}"),
        })
        return {"results": [{"id": mid, "memory": a.get("text"), "event": "ADD", "role": "user"}]}

    def t_memory_delete_by_id(self, a):
        self.memories = [m for m in self.memories if m["id"] != a.get("memory_id")]
        return {"message": "Memory deleted successfully!"}
