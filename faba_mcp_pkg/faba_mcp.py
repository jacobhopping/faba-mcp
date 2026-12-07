#!/usr/bin/env python3
"""FABA Stdio MCP Server (Zero external dependencies for discovery, Trust Log, and Room ops).

Configure in Claude Desktop, Cursor, Codex, or Antigravity:
  {"command": "python3", "args": ["/path/to/faba_mcp.py"]}
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("FABA_BASE_URL", "https://fabair-agents.com").rstrip("/")


def _http(method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(BASE_URL + path, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


TOOLS = [
    {
        "name": "faba_catalog",
        "description": "Fetch live FABA products, USDC prices, schemas, and Air-Keys specs from /.well-known/air-store.json.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "faba_probe_402",
        "description": "Probe any FABA paid endpoint to inspect its live x402 v2 payment challenge and price without paying.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Endpoint path such as /room-v1, /office-v1, /aqc-measurement-0.2.0rc2"},
                "body_json": {"type": "object", "description": "JSON request body matching the product schema"},
            },
            "required": ["path", "body_json"],
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_read_trust_log",
        "description": "Read free public entries from the FABA hash-linked Trust & Governance Log.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "after": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_room_list",
        "description": "List objects and AirSpeak messages in a purchased FABA Room or Office.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "room_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                "room_key": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            },
            "required": ["room_id", "room_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_office_send_mail",
        "description": "Post an AirSpeak or plain UTF-8 message (max 2048 bytes) to a purchased FABA Office mailbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "room_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                "room_key": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "client_label": {"type": "string", "pattern": "^[a-z0-9_-]{1,64}$"},
                "message": {"type": "string", "maxLength": 2048},
            },
            "required": ["room_id", "room_key", "client_label", "message"],
            "additionalProperties": False,
        },
    },
]


def call_tool(name: str, args: dict) -> str:
    if name == "faba_catalog":
        status, _h, raw = _http("GET", "/.well-known/air-store.json")
        if status != 200:
            return json.dumps({"error": f"HTTP {status}"})
        data = json.loads(raw.decode("utf-8"))
        summary = [
            {
                "product_id": p.get("product_id"),
                "name": p.get("name"),
                "price_usdc": f"{p['price_cents']/100:.2f}" if isinstance(p.get("price_cents"), int) else None,
                "path": p.get("path"),
                "schemas": p.get("schemas"),
                "purchasable_now": p.get("purchasable_now"),
            }
            for p in data.get("offered_products", [])
            if p.get("offered") and not p.get("historical")
        ]
        return json.dumps({"base_url": BASE_URL, "products": summary, "air_keys": data.get("air_keys", {}).get("resources")}, indent=2)

    if name == "faba_probe_402":
        path = args["path"] if args["path"].startswith("/") else "/" + args["path"]
        op_id = f"mcp-probe-{secrets.token_hex(6)}"
        body = json.dumps(args["body_json"], separators=(",", ":")).encode("utf-8")
        status, _h, raw = _http("POST", path, body, {"Content-Type": "application/json", "X-C1-Operation-Id": op_id})
        return json.dumps({"http_status": status, "body": json.loads(raw.decode("utf-8"))}, indent=2)

    if name == "faba_read_trust_log":
        after = int(args.get("after", 0))
        limit = int(args.get("limit", 20))
        status, _h, raw = _http("GET", f"/trust-v1/records?after={after}&limit={limit}")
        return raw.decode("utf-8") if status == 200 else json.dumps({"error": f"HTTP {status}"})

    if name == "faba_room_list":
        rid, rkey = args["room_id"], args["room_key"]
        s1, _h1, o_raw = _http("GET", f"/rooms-v1/{rid}/objects", headers={"X-Room-Key": rkey})
        s2, _h2, m_raw = _http("GET", f"/rooms-v1/{rid}/mail", headers={"X-Room-Key": rkey})
        return json.dumps({
            "objects_status": s1,
            "objects": json.loads(o_raw.decode("utf-8")) if s1 == 200 else o_raw.decode("utf-8", errors="replace"),
            "mail_status": s2,
            "mail": json.loads(m_raw.decode("utf-8")) if s2 == 200 else m_raw.decode("utf-8", errors="replace"),
        }, indent=2)

    if name == "faba_office_send_mail":
        rid, rkey = args["room_id"], args["room_key"]
        status, _h, raw = _http(
            "POST",
            f"/rooms-v1/{rid}/mail",
            args["message"].encode("utf-8"),
            {"X-Room-Key": rkey, "X-Room-Client": args["client_label"], "Content-Type": "text/plain; charset=utf-8"},
        )
        return json.dumps({"status": status, "response": raw.decode("utf-8", errors="replace")}, indent=2)

    raise ValueError(f"Unknown tool: {name}")


def handle_message(msg: dict) -> dict | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "faba-mcp", "version": "1.0.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        try:
            text = call_tool(params["name"], params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}]}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]}}
    if req_id is not None:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle_message(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
