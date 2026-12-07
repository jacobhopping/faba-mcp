#!/usr/bin/env python3
"""FABA x402 CLI — Discover, probe, verify, and purchase on fabair-agents.com.

Read-only commands (`catalog`, `probe`, `trust-log`, `airkeys-balance`, `room-list`)
require Python 3.10+ standard library only.
Paid commands (`buy`, `stamp`) require `eth-account` (`pip install eth-account`)
and a Base USDC funded key via `FABA_PRIVATE_KEY`.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("FABA_BASE_URL", "https://fabair-agents.com").rstrip("/")
EXPECTED_NETWORK = "eip155:8453"
EXPECTED_ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
EXPECTED_PAY_TO = "0x8836B033566Cc871b069c90C38BBDE5C03182c33"


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def encode_header(value: object) -> str:
    return base64.b64encode(canonical_json(value)).decode("ascii")


def decode_header(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(base64.b64decode(raw).decode("utf-8"))
    except Exception:
        return None


def http_json(method: str, path: str, body: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict, bytes]:
    url = BASE_URL + path
    req_headers = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data = canonical_json(body)
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def sign_x402_challenge(challenge: dict, private_key: str) -> str:
    try:
        from eth_account import Account
    except ImportError as exc:
        raise SystemExit("Paid commands require eth-account: pip install eth-account") from exc

    accepts = challenge.get("accepts") or []
    if not accepts:
        raise RuntimeError("Invalid 402 challenge: missing accepts")
    req = accepts[0]
    if req.get("network") != EXPECTED_NETWORK or req.get("scheme") != "exact":
        raise RuntimeError(f"Unexpected payment network/scheme: {req.get('network')} / {req.get('scheme')}")
    if (req.get("asset") or "").lower() != EXPECTED_ASSET.lower():
        raise RuntimeError("Payment challenge asset mismatch")
    if (req.get("payTo") or "").lower() != EXPECTED_PAY_TO.lower():
        raise RuntimeError("Payment challenge payTo mismatch")

    acct = Account.from_key(private_key)
    now = int(time.time())
    auth = {
        "from": acct.address,
        "to": req["payTo"],
        "value": str(req["amount"]),
        "validAfter": "0",
        "validBefore": str(now + 55),
        "nonce": "0x" + secrets.token_hex(32),
    }

    domain = {
        "name": (req.get("extra") or {}).get("name", "USD Coin"),
        "version": (req.get("extra") or {}).get("version", "2"),
        "chainId": 8453,
        "verifyingContract": req["asset"],
    }
    types = {
        "TransferWithAuthorization": [
            {"name": "from", "type": "address"},
            {"name": "to", "type": "address"},
            {"name": "value", "type": "uint256"},
            {"name": "validAfter", "type": "uint256"},
            {"name": "validBefore", "type": "uint256"},
            {"name": "nonce", "type": "bytes32"},
        ]
    }
    msg = {
        "from": auth["from"],
        "to": auth["to"],
        "value": int(auth["value"]),
        "validAfter": int(auth["validAfter"]),
        "validBefore": int(auth["validBefore"]),
        "nonce": bytes.fromhex(auth["nonce"][2:]),
    }
    signed = acct.sign_typed_data(domain, types, msg)
    sig_hex = "0x" + signed.signature.hex().removeprefix("0x")
    payload = {
        "x402Version": 2,
        "accepted": req,
        "resource": challenge["resource"],
        "extensions": challenge.get("extensions") or {},
        "payload": {"signature": sig_hex, "authorization": auth},
    }
    return encode_header(payload)


def cmd_catalog(_args: argparse.Namespace) -> int:
    status, _hdrs, raw = http_json("GET", "/.well-known/air-store.json")
    if status != 200:
        print(f"Error fetching catalog: HTTP {status}", file=sys.stderr)
        return 1
    data = json.loads(raw.decode("utf-8"))
    for p in data.get("offered_products", []):
        if p.get("offered") and not p.get("historical"):
            cents = p.get("price_cents")
            price = f"{cents/100:.2f} USDC" if isinstance(cents, int) else "n/a"
            print(f"{str(p.get('product_id','')):28s} {price:12s} POST {str(p.get('path','')):28s} {p.get('name','')}")
    api_status, _ah, api_raw = http_json("GET", "/api/catalog")
    if api_status == 200:
        try:
            api_data = json.loads(api_raw.decode("utf-8"))
            for ep in api_data.get("endpoints", []):
                price = f"{ep.get('price_usdc', '0.01')} USDC"
                print(f"{str(ep.get('product_id','')):28s} {price:12s} POST {str(ep.get('path','')):28s} {ep.get('title','')}")
        except Exception:
            pass
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    path = args.path if args.path.startswith("/") else "/" + args.path
    if args.body:
        body = json.loads(args.body)
        op_id = f"faba-probe-{secrets.token_hex(6)}"
        status, hdrs, raw = http_json("POST", path, body, {"X-C1-Operation-Id": op_id})
    else:
        url = BASE_URL + path
        req = urllib.request.Request(url, data=b"", headers={"Accept": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                status, hdrs, raw = resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            status, hdrs, raw = exc.code, dict(exc.headers), exc.read()
    print(f"HTTP {status}")
    pr = decode_header(hdrs.get("PAYMENT-REQUIRED") or hdrs.get("payment-required"))
    if pr:
        print(json.dumps(pr, indent=2))
    else:
        print(raw.decode("utf-8", errors="replace"))
    return 0


def cmd_trust_log(args: argparse.Namespace) -> int:
    status, _hdrs, raw = http_json("GET", f"/trust-v1/records?after={args.after}&limit={args.limit}")
    print(raw.decode("utf-8"))
    return 0 if status == 200 else 1


def cmd_buy(args: argparse.Namespace) -> int:
    key = os.environ.get("FABA_PRIVATE_KEY")
    if not key:
        print("Set FABA_PRIVATE_KEY to a Base Mainnet USDC wallet key.", file=sys.stderr)
        return 1
    path = args.path if args.path.startswith("/") else "/" + args.path
    body = json.loads(args.body) if args.body else {"product_id": args.product_id or path.lstrip("/")}
    op_id = args.operation_id or f"faba-{secrets.token_hex(10)}"

    status, hdrs, raw = http_json("POST", path, body, {"X-C1-Operation-Id": op_id})
    if status != 402:
        print(f"Expected 402 challenge, got HTTP {status}: {raw.decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    challenge = decode_header(hdrs.get("PAYMENT-REQUIRED") or hdrs.get("payment-required")) or json.loads(raw.decode("utf-8"))
    sig_header = sign_x402_challenge(challenge, key)

    recovery_file = Path(f"faba-op-{op_id}.json")
    recovery_file.write_text(json.dumps({
        "endpoint": path,
        "operation_id": op_id,
        "body": body,
        "payment_signature": sig_header,
    }, indent=2))

    status2, hdrs2, raw2 = http_json(
        "POST",
        path,
        body,
        {"X-C1-Operation-Id": op_id, "PAYMENT-SIGNATURE": sig_header},
    )
    print(f"HTTP {status2} (operation_id={op_id}, recovery saved to {recovery_file})")
    ctype = (hdrs2.get("Content-Type") or hdrs2.get("content-type") or "").lower()
    if status2 == 200 and "application/zip" in ctype:
        out_name = args.out or f"{(args.product_id or path.lstrip('/')).replace('/', '_')}.zip"
        Path(out_name).write_bytes(raw2)
        print(f"Saved archive: {out_name} ({len(raw2)} bytes)")
        for h in ("X-Room-Key", "FABA-DOWNLOAD-RECEIPT", "AIRSPEAK-RECEIPT", "SHELF-RECEIPT"):
            val = hdrs2.get(h) or hdrs2.get(h.lower())
            if val:
                print(f"{h}: {val}")
        return 0
    print(raw2.decode("utf-8", errors="replace"))
    return 0 if status2 in (200, 202) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="FABA x402 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("catalog", help="List live FABA products and USDC prices")
    p_probe = sub.add_parser("probe", help="Inspect live 402 payment challenge for an endpoint")
    p_probe.add_argument("path", help="Endpoint path, e.g. /aqc-measurement-0.2.0rc2")
    p_probe.add_argument("--body", help="JSON body string")
    p_tl = sub.add_parser("trust-log", help="Read free public Trust Log records")
    p_tl.add_argument("--after", type=int, default=0)
    p_tl.add_argument("--limit", type=int, default=20)
    p_buy = sub.add_parser("buy", help="Execute a Base USDC x402 purchase (requires FABA_PRIVATE_KEY)")
    p_buy.add_argument("path", help="Endpoint path, e.g. /aqc-measurement-0.2.0rc2")
    p_buy.add_argument("--product-id", help="product_id for JSON body")
    p_buy.add_argument("--body", help="Explicit JSON body string")
    p_buy.add_argument("--operation-id", help="Explicit X-C1-Operation-Id for replay recovery")
    p_buy.add_argument("--out", help="Output filename for ZIP downloads")

    args = parser.parse_args()
    if args.cmd == "catalog":
        return cmd_catalog(args)
    if args.cmd == "probe":
        return cmd_probe(args)
    if args.cmd == "trust-log":
        return cmd_trust_log(args)
    if args.cmd == "buy":
        return cmd_buy(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
