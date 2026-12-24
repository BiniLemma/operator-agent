"""A small MCP client over Streamable HTTP (JSON or SSE answers), used for the Sim Hours relay and the world's tools.

It sends initialize once, then notifications/initialized, then tools/call; it keeps the Mcp-Session-Id the server
gives. Credentials come from the caller (read from the environment); they are never logged.
"""
from __future__ import annotations

import itertools
import json

import httpx


class MCPError(RuntimeError):
    pass


class MCPClient:
    def __init__(self, url: str, headers: dict | None = None, timeout: float = 60.0):
        self.url = url
        self.headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **(headers or {})}
        self.http = httpx.Client(timeout=timeout)
        self.session_id = None
        self.protocol = None
        self.ids = itertools.count(1)
        self.ready = False

    def _post(self, payload: dict, expect_result: bool = True):
        h = dict(self.headers)
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            h["MCP-Protocol-Version"] = self.protocol
        r = self.http.post(self.url, headers=h, json=payload)
        if r.headers.get("mcp-session-id"):
            self.session_id = r.headers["mcp-session-id"]
        if r.status_code >= 400:
            raise MCPError(f"HTTP {r.status_code}: {r.text[:300]}")
        if not expect_result or r.status_code == 202 or not r.content:
            return None
        if "text/event-stream" in r.headers.get("content-type", ""):
            msg = None
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        d = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if d.get("id") == payload.get("id"):
                        msg = d
            if msg is None:
                raise MCPError("no answer in the event stream")
        else:
            msg = r.json()
        if "error" in msg:
            raise MCPError(json.dumps(msg["error"])[:400])
        return msg.get("result")

    def initialize(self) -> None:
        res = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "binyam-operator", "version": "1.0.0"}}})
        self.protocol = (res or {}).get("protocolVersion", "2025-06-18")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_result=False)
        self.ready = True

    def list_tools(self) -> list[dict]:
        if not self.ready:
            self.initialize()
        out, cursor = [], None
        while True:
            res = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "tools/list",
                              "params": {"cursor": cursor} if cursor else {}})
            out += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return out

    def call(self, name: str, args: dict | None = None):
        if not self.ready:
            self.initialize()
        res = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "tools/call",
                          "params": {"name": name, "arguments": args or {}}})
        return unwrap_result(res)


def unwrap_result(res) -> dict:
    """Return the tool's answer as a dict. Sim Hours wraps world answers as {ok, data: {response}, error}."""
    if res is None:
        return {}
    failed = bool(res.get("isError"))
    out = res.get("structuredContent")
    if out is None:
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            out = json.loads(joined)
        except ValueError:
            out = {"text": joined}
    if isinstance(out, dict) and "ok" in out and ("data" in out or "error" in out):
        if out.get("ok") is False:
            err = out.get("error") or {}
            return {"is_error": True, "error": err.get("code", "error") if isinstance(err, dict) else str(err),
                    "message": err.get("message", "") if isinstance(err, dict) else ""}
        data = out.get("data")
        out = data.get("response", data) if isinstance(data, dict) else data
    if failed:
        out = {"is_error": True, **(out if isinstance(out, dict) else {"data": out})}
    return out if isinstance(out, dict) else {"data": out}
