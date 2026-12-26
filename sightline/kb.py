"""Knowledge-base upload helper (presigned S3 POST) for Meko."""

from __future__ import annotations

import base64
import hashlib
import time
import urllib.request

from . import settings as S


def _multipart(fields: dict, filename: str, data: bytes, content_type: str = "text/markdown"):
    boundary = "----sightlineBoundary7d91f3"
    out = []
    for k, v in fields.items():
        out.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    out.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
    )
    out.append(data)
    out.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(out), boundary


def upload_document(meko, conversation_id: str, path: str, filename: str,
                    datapack_id: str | None = None, agent_id: str | None = None) -> dict:
    dp = datapack_id or S.DATAPACK_ID
    agent = agent_id or S.LIBRARIAN_AGENT
    data = open(path, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    head = base64.b64encode(data[:3072]).decode()
    res = meko.call_tool("knowledgebase_upload_document", {
        "filename": filename, "size": len(data), "content_hash": sha,
        "content_head_base64": head, "conversation_id": conversation_id,
        "datapack_id": dp, "agent_id": agent,
    })
    if not res.get("ok"):
        raise RuntimeError(f"knowledgebase_upload_document failed: {res.get('data')}")
    d = res["data"]
    key = d.get("key") or d.get("document_key")
    if d.get("already_uploaded"):
        return {"key": key, "already_uploaded": True, "sha256": sha, "size": len(data)}
    url = d.get("url") or d.get("upload_url")
    fields = d.get("fields") or {}
    body, boundary = _multipart(fields, filename, data)
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        status = resp.status
    if status not in (200, 201, 204):
        raise RuntimeError(f"S3 upload failed with HTTP {status}")
    return {"key": key, "already_uploaded": False, "sha256": sha, "size": len(data)}


def wait_indexed(meko, conversation_id: str, document_key: str, datapack_id: str | None = None,
                 timeout_s: float = 300.0) -> str:
    dp = datapack_id or S.DATAPACK_ID
    t0 = time.time()
    state = "unknown"
    while time.time() - t0 < timeout_s:
        time.sleep(5)
        r = meko.call_tool("knowledgebase_document_status", {
            "document_key": document_key, "conversation_id": conversation_id, "datapack_id": dp,
        })
        state = ((r.get("data") or {}).get("state") or "unknown")
        if state in ("completed", "failed"):
            break
    return state
