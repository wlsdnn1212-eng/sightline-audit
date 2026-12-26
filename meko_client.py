"""Minimal Meko MCP client (stdlib only).

Speaks JSON-RPC 2.0 over the streamable-HTTP MCP endpoint at
https://mcp.mekodata.ai/mcp.  Meko answers a POST with an SSE stream
(``event: message`` / ``data: {...}``); this client reads every event,
returns the JSON-RPC response that matches the request id, and ignores
server notifications.

Auth: Authorization: Bearer <user API key, mko_tkn_...>

Usage:
    from meko_client import MekoClient
    meko = MekoClient()                # reads MEKO_API_KEY from the env
    print(meko.list_tools())
    out = meko.call_tool("datapack_list", {})
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

MCP_URL = "https://mcp.mekodata.ai/mcp"
PROTOCOL_VERSION = "2025-06-18"


class MekoMCPError(RuntimeError):
    """Raised when the MCP server answers with a JSON-RPC error."""

    def __init__(self, code: int | None, message: str, data: Any = None):
        super().__init__(f"MCP error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


class MekoClient:
    def __init__(
        self,
        api_key: str | None = None,
        url: str = MCP_URL,
        timeout: float = 120.0,
        max_retries: int = 2,
    ):
        self.api_key = api_key or os.environ.get("MEKO_API_KEY", "")
        if not self.api_key:
            raise RuntimeError(
                "No Meko API key: set MEKO_API_KEY or pass api_key=..."
            )
        self.url = url
        self.timeout = timeout
        self.max_retries = max_retries
        self._next_id = 0
        self._initialized = False
        self.server_info: dict[str, Any] = {}
        self.call_log: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ transport
    def _post(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": PROTOCOL_VERSION,
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read().decode("utf-8", errors="replace")
        if "text/event-stream" in ctype:
            events = []
            for line in raw.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if data:
                        try:
                            events.append(json.loads(data))
                        except json.JSONDecodeError:
                            events.append({"raw": data})
            return events
        if not raw.strip():
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return [{"raw": raw}]
        return parsed if isinstance(parsed, list) else [parsed]

    # ------------------------------------------------------------------ protocol
    def initialize(self) -> dict[str, Any]:
        self._next_id += 1
        rid = self._next_id
        events = self._post(
            {
                "jsonrpc": "2.0",
                "id": rid,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "sightline-audit", "version": "1.0.0"},
                },
            }
        )
        result = self._pick(events, rid)
        self.server_info = result.get("serverInfo", {})
        # polite client handshake (notification, no id, no response expected)
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            pass
        self._initialized = True
        return result

    @staticmethod
    def _pick(events: list[dict[str, Any]], rid: int) -> dict[str, Any]:
        for ev in events:
            if ev.get("id") == rid and ("result" in ev or "error" in ev):
                if "error" in ev:
                    err = ev["error"]
                    raise MekoMCPError(err.get("code"), err.get("message", ""), err.get("data"))
                return ev["result"]
        raise MekoMCPError(None, f"no JSON-RPC response for id {rid}: {events[:2]}")

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._initialized:
            self.initialize()
        self._next_id += 1
        rid = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            payload["params"] = params
        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                events = self._post(payload)
                return self._pick(events, rid)
            except (urllib.error.URLError, TimeoutError, ConnectionError, MekoMCPError) as exc:
                last_err = exc
                # JSON-RPC errors are deterministic; only retry transport errors
                if isinstance(exc, MekoMCPError):
                    raise
                if attempt < self.max_retries:
                    time.sleep(1.0 + attempt)
        raise last_err  # type: ignore[misc]

    # ------------------------------------------------------------------ public API
    def list_tools(self) -> list[dict[str, Any]]:
        res = self._request("tools/list", {})
        return res.get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a Meko MCP tool and return a normalized envelope.

        Returns {"ok": bool, "data": <structured or parsed text>, "raw": <mcp result>,
                 "text": <text content or "">}
        """
        t0 = time.perf_counter()
        res = self._request("tools/call", {"name": name, "arguments": arguments})
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.call_log.append(
            {"tool": name, "arguments": arguments, "elapsed_ms": round(elapsed_ms, 1)}
        )
        is_error = bool(res.get("isError", False))
        text_parts: list[str] = []
        for item in res.get("content", []) or []:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(item.get("text", ""))
        text = "\n".join(text_parts)
        data: Any = res.get("structuredContent")
        if data is None and text:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = text
        if isinstance(data, dict) and data.get("error") and "message" not in data:
            is_error = True
        return {
            "ok": not is_error,
            "data": data,
            "text": text,
            "raw": res,
            "elapsed_ms": round(elapsed_ms, 1),
        }
