#!/usr/bin/env python3
"""FABA x402 CLI — Discover, probe, verify, purchase, and safely replay on fabair-agents.com.

Read-only commands (`catalog`, `probe`, `trust-log`, `gauntlet`) and idempotent `replay`
require Python 3.9+ standard library only.
Paid `buy` requires `eth-account` (`pip install eth-account`) and a Base USDC funded key
via `FABA_PRIVATE_KEY`.

Double-spend & one-time key safety:
- Uses a POSIX `fcntl.flock` hash-chained `ReceiptLedger` (`0600`) to lock
  `(operation_id, endpoint, payload_sha256)` BEFORE transmitting payment.
- On `HTTP 202` (`PAYMENT_PENDING`) or network uncertainty, persists the bound
  authorization atomically (`0600`) and unconditionally BLOCKS any fresh-`operation_id`
  retry of the same duplicate payload while pending.
- Use `faba-cli replay <op_id>` to replay the exact bound authorization safely.
- Persists any returned one-time `X-Room-Key` atomically (`0600`) before output.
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
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    from .receipt_ledger import (
        LedgerError,
        ReceiptLedger,
        STATE_COMMITTED,
        STATE_DEFINITIVELY_FAILED,
        atomic_write_private_bytes,
        canonical_json_bytes,
        ensure_private_dir,
        load_bound_operation,
        persist_one_time_room_key,
        save_bound_operation,
        sha256_bytes,
        sha256_canonical,
        validate_operation_id,
    )
except ImportError:  # pragma: no cover - direct script execution fallback
    from receipt_ledger import (  # type: ignore
        LedgerError,
        ReceiptLedger,
        STATE_COMMITTED,
        STATE_DEFINITIVELY_FAILED,
        atomic_write_private_bytes,
        canonical_json_bytes,
        ensure_private_dir,
        load_bound_operation,
        persist_one_time_room_key,
        save_bound_operation,
        sha256_bytes,
        sha256_canonical,
        validate_operation_id,
    )

VERSION = "1.6.0"
BASE_URL = os.environ.get("FABA_BASE_URL", "https://fabair-agents.com").rstrip("/")
EXPECTED_NETWORK = "eip155:8453"
EXPECTED_ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
EXPECTED_PAY_TO = "0x8836B033566Cc871b069c90C38BBDE5C03182c33"
PAYMENT_PENDING_STATE = "PAYMENT_PENDING"
TRIAL_EXCLUDED_PATHS = frozenset({"/api/board-post-v1", "/api/agent-gauntlet-v1"})


def canonical_json(value: object) -> bytes:
    return canonical_json_bytes(value)


def encode_header(value: object) -> str:
    return base64.b64encode(canonical_json(value)).decode("ascii")


def decode_header(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(base64.b64decode(raw).decode("utf-8"))
    except Exception:
        return None


def _get_header_ci(headers: Dict[str, str], name: str) -> Optional[str]:
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return v
    return None


def _resolve_state_dir(args: argparse.Namespace) -> Path:
    cli_val = getattr(args, "state_dir", None)
    if cli_val:
        return ensure_private_dir(Path(cli_val).expanduser())
    env_val = os.environ.get("FABA_STATE_DIR")
    if env_val:
        return ensure_private_dir(Path(env_val).expanduser())
    return ensure_private_dir(Path.home() / ".faba")


def http_json(
    method: str,
    path: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> Tuple[int, dict, bytes]:
    url = BASE_URL + path
    req_headers = {"Accept": "application/json", "User-Agent": f"faba-cli/{VERSION}", **(headers or {})}
    data = None
    if body is not None:
        data = canonical_json(body)
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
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
    sig_hex = signed.signature.hex()
    if sig_hex.startswith("0x"):
        sig_hex = sig_hex[2:]
    sig_hex = "0x" + sig_hex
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


def _run_free_trial(path: str, raw_body_str: Optional[str]) -> int:
    if path in TRIAL_EXCLUDED_PATHS or not path.startswith("/api/"):
        print(
            f"Free trial (--trial / X-FABA-Trial: 1) is available on FABA's 15 read/compute /api/*-v1 "
            f"endpoints only (excludes write-state {', '.join(sorted(TRIAL_EXCLUDED_PATHS))} and store downloads).",
            file=sys.stderr,
        )
        return 1
    if not raw_body_str:
        print("Free trial (--trial) requires --body '<json>' matching the endpoint schema.", file=sys.stderr)
        return 1
    try:
        body = json.loads(raw_body_str)
    except json.JSONDecodeError as exc:
        print(f"Invalid --body JSON: {exc}", file=sys.stderr)
        return 1
    status, hdrs, raw = http_json("POST", path, body, {"X-FABA-Trial": "1"})
    rem = _get_header_ci(hdrs, "X-FABA-Trial-Remaining")
    if rem is not None:
        print(f"HTTP {status} (free_trial, remaining={rem})")
    else:
        print(f"HTTP {status}")
    pr = decode_header(_get_header_ci(hdrs, "PAYMENT-REQUIRED"))
    if status == 402 and pr:
        print(json.dumps(pr, indent=2))
    else:
        print(raw.decode("utf-8", errors="replace"))
    return 0 if status == 200 else 1


def cmd_probe(args: argparse.Namespace) -> int:
    path = args.path if args.path.startswith("/") else "/" + args.path
    if getattr(args, "trial", False):
        return _run_free_trial(path, args.body)
    if args.body:
        body = json.loads(args.body)
        op_id = f"faba-probe-{secrets.token_hex(6)}"
        status, hdrs, raw = http_json("POST", path, body, {"X-C1-Operation-Id": op_id})
    else:
        url = BASE_URL + path
        req = urllib.request.Request(
            url,
            data=b"",
            headers={"Accept": "application/json", "User-Agent": f"faba-cli/{VERSION}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                status, hdrs, raw = resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            status, hdrs, raw = exc.code, dict(exc.headers), exc.read()
    print(f"HTTP {status}")
    pr = decode_header(_get_header_ci(hdrs, "PAYMENT-REQUIRED"))
    if pr:
        print(json.dumps(pr, indent=2))
    else:
        print(raw.decode("utf-8", errors="replace"))
    return 0


def cmd_trust_log(args: argparse.Namespace) -> int:
    status, _hdrs, raw = http_json("GET", f"/trust-v1/records?after={args.after}&limit={args.limit}")
    print(raw.decode("utf-8"))
    return 0 if status == 200 else 1


def cmd_gauntlet(args: argparse.Namespace) -> int:
    cid = str(args.challenge_id or "faba-gauntlet-v1")
    if args.challenge:
        qs = urllib.parse.urlencode([("challenge_id", cid)])
        status, _hdrs, raw = http_json("GET", f"/gauntlet/challenge.json?{qs}")
    else:
        limit = max(1, min(200, int(args.limit)))
        qs = urllib.parse.urlencode([("challenge_id", cid), ("limit", str(limit))])
        status, _hdrs, raw = http_json("GET", f"/gauntlet/leaderboard.json?{qs}")
    print(raw.decode("utf-8", errors="replace"))
    return 0 if status == 200 else 1


def _extract_room_key_and_id(headers: Dict[str, str], raw_body: bytes, ctype: str) -> Tuple[Optional[str], Optional[str]]:
    room_key = _get_header_ci(headers, "X-Room-Key")
    room_id = _get_header_ci(headers, "X-Room-Id")
    if "application/json" in ctype or (raw_body.startswith(b"{") and not "application/zip" in ctype):
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                if not room_key and isinstance(parsed.get("room_key"), str) and parsed["room_key"].strip():
                    room_key = parsed["room_key"].strip()
                if not room_id and isinstance(parsed.get("room_id"), str) and parsed["room_id"].strip():
                    room_id = parsed["room_id"].strip()
                if not room_id and isinstance(parsed.get("receipt"), dict):
                    rid = parsed["receipt"].get("room_id")
                    if isinstance(rid, str) and rid.strip():
                        room_id = rid.strip()
        except Exception:
            pass
    return room_key, room_id


def _extract_receipt_digest(headers: Dict[str, str], raw_body: bytes) -> str:
    for hdr_name in ("FABA-DOWNLOAD-RECEIPT", "AIRSPEAK-RECEIPT", "SHELF-RECEIPT", "PAYMENT-RESPONSE"):
        val = _get_header_ci(headers, hdr_name)
        if val:
            return sha256_bytes(val.encode("utf-8"))
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
        if isinstance(parsed, dict):
            if isinstance(parsed.get("receipt_sha256"), str) and len(parsed["receipt_sha256"]) == 64:
                return parsed["receipt_sha256"].lower()
            if isinstance(parsed.get("receipt"), dict):
                return sha256_canonical(parsed["receipt"])
    except Exception:
        pass
    return sha256_bytes(raw_body)


def _handle_paid_response(
    *,
    ledger: ReceiptLedger,
    state_dir: Path,
    op_id: str,
    path: str,
    body: Dict[str, Any],
    payload_sha256: str,
    sig_header: str,
    status2: int,
    hdrs2: Dict[str, str],
    raw2: bytes,
    out_override: Optional[str] = None,
    product_id_hint: Optional[str] = None,
) -> int:
    ctype = (_get_header_ci(hdrs2, "Content-Type") or "").lower()

    if status2 == 200:
        room_key_path_str: Optional[str] = None
        room_key, room_id = _extract_room_key_and_id(hdrs2, raw2, ctype)
        # Persist one-time X-Room-Key ATOMICALLY (0600) BEFORE archive writes or stdout!
        if room_key:
            rk_path = persist_one_time_room_key(
                state_dir,
                operation_id=op_id,
                endpoint=path,
                room_key=room_key,
                room_id=room_id,
            )
            room_key_path_str = str(rk_path)

        receipt_digest = _extract_receipt_digest(hdrs2, raw2)
        saved_out_path: Optional[str] = None
        if "application/zip" in ctype:
            out_name = out_override or f"{(product_id_hint or path.lstrip('/')).replace('/', '_')}.zip"
            atomic_write_private_bytes(Path(out_name), raw2, mode=0o644)
            saved_out_path = str(Path(out_name))

        bound_path = save_bound_operation(
            state_dir,
            operation_id=op_id,
            endpoint=path,
            body=body,
            payload_sha256=payload_sha256,
            payment_signature=sig_header,
            state=STATE_COMMITTED,
            http_status=200,
            out_path=saved_out_path,
            room_key_path=room_key_path_str,
            receipt_digest=receipt_digest,
        )
        ledger.record_committed(
            op_id,
            path,
            payload_sha256=payload_sha256,
            receipt_digest=receipt_digest,
            http_status=200,
            reason="HTTP 200 x402 purchase committed",
        )

        print(f"HTTP 200 (operation_id={op_id}, bound_record={bound_path})")
        if room_key_path_str:
            print(f"One-time room key persisted atomically (0600): {room_key_path_str}")
        if saved_out_path:
            print(f"Saved archive: {saved_out_path} ({len(raw2)} bytes)")
            for h in ("X-Room-Key", "FABA-DOWNLOAD-RECEIPT", "AIRSPEAK-RECEIPT", "SHELF-RECEIPT"):
                val = _get_header_ci(hdrs2, h)
                if val:
                    print(f"{h}: {val}")
            return 0
        print(raw2.decode("utf-8", errors="replace"))
        return 0

    if status2 == 202:
        bound_path = save_bound_operation(
            state_dir,
            operation_id=op_id,
            endpoint=path,
            body=body,
            payload_sha256=payload_sha256,
            payment_signature=sig_header,
            state=PAYMENT_PENDING_STATE,
            http_status=202,
            out_path=out_override,
        )
        print(
            f"HTTP 202 PAYMENT_PENDING (operation_id={op_id}, bound_record={bound_path}). "
            f"DO NOT re-sign or retry with a fresh operation-id! Run: faba-cli replay {op_id}",
            file=sys.stderr,
        )
        print(raw2.decode("utf-8", errors="replace"))
        return 0

    if status2 in (400, 402, 405, 503):
        save_bound_operation(
            state_dir,
            operation_id=op_id,
            endpoint=path,
            body=body,
            payload_sha256=payload_sha256,
            payment_signature=sig_header,
            state=STATE_DEFINITIVELY_FAILED,
            http_status=status2,
            out_path=out_override,
        )
        ledger.record_definitively_failed(
            op_id,
            path,
            payload_sha256=payload_sha256,
            http_status=status2,
            reason=f"HTTP {status2} pre-settlement refusal",
        )
        print(f"HTTP {status2} (operation_id={op_id}, reconciled DEFINITIVELY_FAILED)", file=sys.stderr)
        print(raw2.decode("utf-8", errors="replace"))
        return 1

    # Unexpected 5xx or ambiguous status: preserve PENDING_UNKNOWN_EFFECT to prevent double-spend!
    bound_path = save_bound_operation(
        state_dir,
        operation_id=op_id,
        endpoint=path,
        body=body,
        payload_sha256=payload_sha256,
        payment_signature=sig_header,
        state=PAYMENT_PENDING_STATE,
        http_status=status2,
        out_path=out_override,
    )
    print(
        f"HTTP {status2} uncertain outcome (operation_id={op_id}, bound_record={bound_path}). "
        f"Keeping PENDING_UNKNOWN_EFFECT to prevent double-spend; replay via: faba-cli replay {op_id}",
        file=sys.stderr,
    )
    print(raw2.decode("utf-8", errors="replace"))
    return 1


def cmd_buy(args: argparse.Namespace) -> int:
    path = args.path if args.path.startswith("/") else "/" + args.path
    if getattr(args, "trial", False):
        return _run_free_trial(path, args.body)

    key = os.environ.get("FABA_PRIVATE_KEY")
    if not key:
        print("Set FABA_PRIVATE_KEY to a Base Mainnet USDC wallet key (or pass --trial for 3 free daily calls on read/compute /api/*-v1).", file=sys.stderr)
        return 1

    body = json.loads(args.body) if args.body else {"product_id": args.product_id or path.lstrip("/")}
    op_id = args.operation_id or f"faba-{secrets.token_hex(10)}"
    try:
        validate_operation_id(op_id, faba_strict=True)
    except LedgerError as exc:
        print(f"Invalid operation_id: {exc}", file=sys.stderr)
        return 1

    state_dir = _resolve_state_dir(args)
    ledger = ReceiptLedger(state_dir / "ledger.jsonl", faba_strict_ids=True)
    payload_sha256 = sha256_canonical(body)

    # Atomic check-and-reserve under POSIX flock BEFORE probing, signing, or transmitting!
    decision, _entry = ledger.begin_operation(
        op_id,
        path,
        payload_sha256=payload_sha256,
        is_idempotent_replay=False,
        reason="write-ahead lock before x402 buy",
    )
    if not decision.allowed:
        print(f"BLOCKED [{decision.decision}]: {decision.reason}", file=sys.stderr)
        return 2

    # Probe 402 challenge and sign EIP-3009 authorization; reconcile failure cleanly if aborted pre-send
    try:
        status, hdrs, raw = http_json("POST", path, body, {"X-C1-Operation-Id": op_id})
        if status != 402:
            ledger.record_definitively_failed(
                op_id,
                path,
                payload_sha256=payload_sha256,
                http_status=status,
                reason=f"402 probe returned HTTP {status} before payment signing",
            )
            print(
                f"Expected 402 challenge, got HTTP {status}: {raw.decode('utf-8', errors='replace')}",
                file=sys.stderr,
            )
            return 1
        challenge = decode_header(_get_header_ci(hdrs, "PAYMENT-REQUIRED")) or json.loads(raw.decode("utf-8"))
        sig_header = sign_x402_challenge(challenge, key)
    except BaseException as exc:
        ledger.record_definitively_failed(
            op_id,
            path,
            payload_sha256=payload_sha256,
            http_status=None,
            reason=f"aborted before paid transmission: {type(exc).__name__}",
        )
        if isinstance(exc, SystemExit):
            raise
        print(f"Aborted before payment transmission: {exc}", file=sys.stderr)
        return 1

    # Persist exact bound authorization atomically (0600) BEFORE sending paid POST!
    bound_path = save_bound_operation(
        state_dir,
        operation_id=op_id,
        endpoint=path,
        body=body,
        payload_sha256=payload_sha256,
        payment_signature=sig_header,
        state=PAYMENT_PENDING_STATE,
        http_status=None,
        out_path=args.out,
    )

    try:
        status2, hdrs2, raw2 = http_json(
            "POST",
            path,
            body,
            {"X-C1-Operation-Id": op_id, "PAYMENT-SIGNATURE": sig_header},
        )
    except Exception as exc:
        # Network timeout/drop AFTER transmitting payment -> keep PENDING_UNKNOWN_EFFECT!
        print(
            f"Network error during paid POST ({exc}); bound authorization preserved at {bound_path}. "
            f"DO NOT re-sign! Replay safely with: faba-cli replay {op_id}",
            file=sys.stderr,
        )
        return 2

    return _handle_paid_response(
        ledger=ledger,
        state_dir=state_dir,
        op_id=op_id,
        path=path,
        body=body,
        payload_sha256=payload_sha256,
        sig_header=sig_header,
        status2=status2,
        hdrs2=hdrs2,
        raw2=raw2,
        out_override=args.out,
        product_id_hint=args.product_id,
    )


def cmd_replay(args: argparse.Namespace) -> int:
    op_id = args.operation_id
    try:
        validate_operation_id(op_id, faba_strict=True)
    except LedgerError as exc:
        print(f"Invalid operation_id: {exc}", file=sys.stderr)
        return 1

    state_dir = _resolve_state_dir(args)
    try:
        bound = load_bound_operation(state_dir, op_id)
    except (FileNotFoundError, LedgerError) as exc:
        print(f"Replay refused: {exc}", file=sys.stderr)
        return 2

    path = str(bound["endpoint"])
    body = dict(bound["body"])
    payload_sha256 = str(bound["payload_sha256"])
    sig_header = str(bound["payment_signature"])
    out_override = args.out or bound.get("out_path")

    ledger = ReceiptLedger(state_dir / "ledger.jsonl", faba_strict_ids=True)
    decision, _entry = ledger.begin_operation(
        op_id,
        path,
        payload_sha256=payload_sha256,
        is_idempotent_replay=True,
        reason="exact bound idempotent replay",
    )
    if not decision.allowed:
        if decision.decision == "ALREADY_COMMITTED_USE_CACHED":
            print(
                f"Operation {op_id} is ALREADY COMMITTED (receipt={decision.cached_receipt_digest}). "
                f"Not re-sending payment."
            )
            if bound.get("room_key_path"):
                print(f"Saved one-time room key: {bound['room_key_path']}")
            if bound.get("out_path"):
                print(f"Saved archive: {bound['out_path']}")
            return 0
        print(f"REPLAY BLOCKED [{decision.decision}]: {decision.reason}", file=sys.stderr)
        return 2

    try:
        status2, hdrs2, raw2 = http_json(
            "POST",
            path,
            body,
            {"X-C1-Operation-Id": op_id, "PAYMENT-SIGNATURE": sig_header},
        )
    except Exception as exc:
        print(
            f"Network error during replay of {op_id} ({exc}); state remains PENDING_UNKNOWN_EFFECT. "
            f"Retry later with: faba-cli replay {op_id}",
            file=sys.stderr,
        )
        return 2

    return _handle_paid_response(
        ledger=ledger,
        state_dir=state_dir,
        op_id=op_id,
        path=path,
        body=body,
        payload_sha256=payload_sha256,
        sig_header=sig_header,
        status2=status2,
        hdrs2=hdrs2,
        raw2=raw2,
        out_override=out_override,
        product_id_hint=body.get("product_id") if isinstance(body, dict) else None,
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=f"FABA x402 CLI v{VERSION}")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("catalog", help="List live FABA products and USDC prices")
    p_probe = sub.add_parser("probe", help="Inspect live 402 challenge or run a free --trial call on read/compute /api/*-v1")
    p_probe.add_argument("path", help="Endpoint path, e.g. /api/contact-clean-v1, /api/rules-check-v1, /api/page-md-v1, /api/url-check-v1, /api/dns-tls-v1, /lumen-isle-v1, /cipher-isle-v1, /abstention-lora-v1")
    p_probe.add_argument("--body", help="JSON body string")
    p_probe.add_argument("--trial", action="store_true", help="Send X-FABA-Trial: 1 (3 free daily calls on read/compute /api/*-v1, zero wallet needed)")
    p_tl = sub.add_parser("trust-log", help="Read free public Trust Log records")
    p_tl.add_argument("--after", type=int, default=0)
    p_tl.add_argument("--limit", type=int, default=20)
    p_g = sub.add_parser("gauntlet", help="Read free FABA Agent Skill Gauntlet leaderboard or 5-trap challenge")
    p_g.add_argument("--challenge", action="store_true", help="Fetch the free 5-trap challenge pack (/gauntlet/challenge.json)")
    p_g.add_argument("--challenge-id", default="faba-gauntlet-v1", help="Challenge pack ID (default faba-gauntlet-v1)")
    p_g.add_argument("--limit", type=int, default=50, help="Leaderboard entries limit (1-200, default 50)")
    p_buy = sub.add_parser("buy", help="Execute a Base USDC x402 purchase (or pass --trial for free read/compute trial)")
    p_buy.add_argument("path", help="Endpoint path, e.g. /api/contact-clean-v1, /api/rules-check-v1, /api/page-md-v1, /api/url-check-v1, /api/dns-tls-v1, /lumen-isle-v1, /cipher-isle-v1, /abstention-lora-v1")
    p_buy.add_argument("--product-id", help="product_id for JSON body")
    p_buy.add_argument("--body", help="Explicit JSON body string")
    p_buy.add_argument("--trial", action="store_true", help="Send X-FABA-Trial: 1 instead of paying (3 free daily calls on read/compute /api/*-v1; zero wallet required)")
    p_buy.add_argument("--operation-id", help="Explicit X-C1-Operation-Id for replay recovery")
    p_buy.add_argument("--out", help="Output filename for ZIP downloads")
    p_buy.add_argument("--state-dir", help="Private directory for flock ledger, bound ops, and room keys (default ~/.faba)")
    p_replay = sub.add_parser("replay", help="Safely replay an exact bound HTTP 202 pending x402 payment without re-signing")
    p_replay.add_argument("operation_id", help="Pending X-C1-Operation-Id to replay")
    p_replay.add_argument("--out", help="Override output filename for ZIP downloads")
    p_replay.add_argument("--state-dir", help="Private directory for flock ledger, bound ops, and room keys (default ~/.faba)")

    args = parser.parse_args(argv)
    if args.cmd == "catalog":
        return cmd_catalog(args)
    if args.cmd == "probe":
        return cmd_probe(args)
    if args.cmd == "trust-log":
        return cmd_trust_log(args)
    if args.cmd == "gauntlet":
        return cmd_gauntlet(args)
    if args.cmd == "buy":
        return cmd_buy(args)
    if args.cmd == "replay":
        return cmd_replay(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
