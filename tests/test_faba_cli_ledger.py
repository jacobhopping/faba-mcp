"""Unit tests for faba-cli POSIX flock ReceiptLedger double-spend & X-Room-Key protection."""

from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest import mock

from faba_mcp_pkg import faba_cli
from faba_mcp_pkg.receipt_ledger import (
    ReceiptLedger,
    STATE_COMMITTED,
    STATE_DEFINITIVELY_FAILED,
    STATE_PENDING_UNKNOWN_EFFECT,
    sha256_canonical,
    verify_ledger_jsonl,
)


def _mock_402_challenge(path: str, amount: str = "1000000") -> tuple[int, dict, bytes]:
    challenge = {
        "x402Version": 2,
        "resource": {"url": f"https://fabair-agents.com{path}", "mimeType": "application/json"},
        "accepts": [
            {
                "scheme": "exact",
                "network": "eip155:8453",
                "amount": amount,
                "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "payTo": "0x8836B033566Cc871b069c90C38BBDE5C03182c33",
                "maxTimeoutSeconds": 60,
                "extra": {"name": "USD Coin", "version": "2"},
            }
        ],
    }
    raw = json.dumps(challenge).encode("utf-8")
    pr = base64.b64encode(raw).decode("ascii")
    return 402, {"PAYMENT-REQUIRED": pr, "Content-Type": "application/json"}, raw


class TestFabaCliDoubleSpendLock(unittest.TestCase):
    def test_http_202_blocks_duplicate_fresh_op_id_and_recovers_via_replay_with_room_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "faba_state"
            fake_sig = base64.b64encode(b'{"x402Version":2,"mock":"sig"}').decode("ascii")
            room_key_hex = "a" * 64
            room_id_hex = "b" * 32
            http_calls = []
            sign_calls = []

            def fake_sign(challenge, private_key):
                sign_calls.append(challenge["resource"]["url"])
                return fake_sig

            # Step 1: buy /room-v1 -> 402 challenge -> paid POST returns HTTP 202 PAYMENT_PENDING
            def http_phase1(method, path, body=None, headers=None):
                http_calls.append((method, path, dict(body or {}), dict(headers or {})))
                if "PAYMENT-SIGNATURE" not in (headers or {}):
                    return _mock_402_challenge(path)
                return (
                    202,
                    {"Content-Type": "application/json"},
                    json.dumps({"status": "pending", "operation_id": headers["X-C1-Operation-Id"]}).encode("utf-8"),
                )

            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "11" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=http_phase1):
                    with mock.patch.object(faba_cli, "sign_x402_challenge", side_effect=fake_sign):
                        rc1 = faba_cli.main([
                            "buy",
                            "/room-v1",
                            "--product-id",
                            "room-month-v1",
                            "--operation-id",
                            "buy-room-001",
                            "--state-dir",
                            str(state_dir),
                        ])
            self.assertEqual(rc1, 0)
            self.assertEqual(len(sign_calls), 1)
            self.assertEqual(len(http_calls), 2)

            # Verify bound op persisted atomically with strict 0600 permissions & PAYMENT_PENDING state
            bound_path = state_dir / "ops" / "buy-room-001.json"
            self.assertTrue(bound_path.is_file())
            self.assertEqual(stat.S_IMODE(bound_path.stat().st_mode), 0o600)
            bound_data = json.loads(bound_path.read_text(encoding="utf-8"))
            self.assertEqual(bound_data["state"], "PAYMENT_PENDING")
            self.assertEqual(bound_data["http_status"], 202)
            self.assertEqual(bound_data["payment_signature"], fake_sig)
            self.assertEqual(bound_data["payload_sha256"], sha256_canonical({"product_id": "room-month-v1"}))

            # Verify hash-chained ledger integrity & zero raw payment signature leak into JSONL
            ledger_path = state_dir / "ledger.jsonl"
            self.assertEqual(stat.S_IMODE(ledger_path.stat().st_mode), 0o600)
            ledger_text = ledger_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_sig, ledger_text)
            ver1 = verify_ledger_jsonl(ledger_path)
            self.assertTrue(ver1.valid, ver1.errors)
            self.assertEqual(ver1.operations["buy-room-001"].state, STATE_PENDING_UNKNOWN_EFFECT)

            # Step 2: Hostile/accidental DOUBLE-SPEND attempt with FRESH op_id + duplicate payload -> BLOCKED!
            http_calls.clear()
            sign_calls.clear()
            stderr_buf = io.StringIO()
            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "11" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=AssertionError("HTTP MUST NOT BE CALLED")):
                    with mock.patch.object(faba_cli, "sign_x402_challenge", side_effect=AssertionError("SIGN MUST NOT BE CALLED")):
                        with mock.patch("sys.stderr", stderr_buf):
                            rc_dup = faba_cli.main([
                                "buy",
                                "/room-v1",
                                "--product-id",
                                "room-month-v1",
                                "--operation-id",
                                "buy-room-002-fresh",
                                "--state-dir",
                                str(state_dir),
                            ])
            self.assertEqual(rc_dup, 2)
            self.assertIn("DUPLICATE_PAYLOAD_WHILE_PENDING", stderr_buf.getvalue())
            self.assertIn("buy-room-001", stderr_buf.getvalue())

            # Step 3: Blind retry via `buy` reusing the SAME op_id while pending -> ALSO BLOCKED!
            stderr_buf2 = io.StringIO()
            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "11" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=AssertionError("HTTP MUST NOT BE CALLED")):
                    with mock.patch("sys.stderr", stderr_buf2):
                        rc_blind = faba_cli.main([
                            "buy",
                            "/room-v1",
                            "--product-id",
                            "room-month-v1",
                            "--operation-id",
                            "buy-room-001",
                            "--state-dir",
                            str(state_dir),
                        ])
            self.assertEqual(rc_blind, 2)
            self.assertIn("BLIND_RETRY_BLOCKED_UNKNOWN_EFFECT", stderr_buf2.getvalue())

            # Step 4: Safe `faba-cli replay buy-room-001` WITHOUT FABA_PRIVATE_KEY -> sends exact bound sig,
            # receives HTTP 200 with one-time X-Room-Key, atomically saves key (0600), commits ledger!
            replay_calls = []

            def http_replay(method, path, body=None, headers=None):
                replay_calls.append((method, path, dict(body or {}), dict(headers or {})))
                resp_body = {
                    "room_id": room_id_hex,
                    "receipt": {"schema": "faba-room-receipt-v1", "room_id": room_id_hex},
                }
                return (
                    200,
                    {
                        "Content-Type": "application/json",
                        "X-Room-Key": room_key_hex,
                        "PAYMENT-RESPONSE": base64.b64encode(b'{"success":true}').decode("ascii"),
                    },
                    json.dumps(resp_body).encode("utf-8"),
                )

            env_no_key = {k: v for k, v in os.environ.items() if k != "FABA_PRIVATE_KEY"}
            with mock.patch.dict(os.environ, env_no_key, clear=True):
                with mock.patch.object(faba_cli, "http_json", side_effect=http_replay):
                    rc_rep = faba_cli.main([
                        "replay",
                        "buy-room-001",
                        "--state-dir",
                        str(state_dir),
                    ])
            self.assertEqual(rc_rep, 0)
            self.assertEqual(len(replay_calls), 1)
            r_method, r_path, r_body, r_hdrs = replay_calls[0]
            self.assertEqual(r_method, "POST")
            self.assertEqual(r_path, "/room-v1")
            self.assertEqual(r_body, {"product_id": "room-month-v1"})
            self.assertEqual(r_hdrs["X-C1-Operation-Id"], "buy-room-001")
            self.assertEqual(r_hdrs["PAYMENT-SIGNATURE"], fake_sig)

            # Verify one-time X-Room-Key persisted atomically with 0600 permissions!
            rk_path = state_dir / "keys" / "buy-room-001.room-key.json"
            self.assertTrue(rk_path.is_file())
            self.assertEqual(stat.S_IMODE(rk_path.stat().st_mode), 0o600)
            rk_doc = json.loads(rk_path.read_text(encoding="utf-8"))
            self.assertEqual(rk_doc["room_key"], room_key_hex)
            self.assertEqual(rk_doc["room_id"], room_id_hex)
            self.assertEqual(rk_doc["operation_id"], "buy-room-001")

            # Verify raw room_key NEVER leaked into JSONL ledger!
            self.assertNotIn(room_key_hex, ledger_path.read_text(encoding="utf-8"))

            # Verify ledger transitioned cleanly to COMMITTED and passes full chain verification
            ver2 = verify_ledger_jsonl(ledger_path)
            self.assertTrue(ver2.valid, ver2.errors)
            self.assertEqual(ver2.operations["buy-room-001"].state, STATE_COMMITTED)

            # Step 5: Re-running `replay buy-room-001` after COMMITTED does NOT hit the network!
            with mock.patch.object(faba_cli, "http_json", side_effect=AssertionError("MUST NOT RE-SEND")):
                rc_cached = faba_cli.main([
                    "replay",
                    "buy-room-001",
                    "--state-dir",
                    str(state_dir),
                ])
            self.assertEqual(rc_cached, 0)

    def test_zip_delivery_with_one_time_room_key_and_tampered_bound_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            out_zip = Path(tmp) / "shelf.zip"
            fake_sig = base64.b64encode(b'{"x402Version":2,"shelf":true}').decode("ascii")
            rk_hex = "c" * 64

            def http_shelf(method, path, body=None, headers=None):
                if "PAYMENT-SIGNATURE" not in (headers or {}):
                    return _mock_402_challenge(path, amount="7000000")
                return (
                    200,
                    {
                        "Content-Type": "application/zip",
                        "X-Room-Key": rk_hex,
                        "SHELF-RECEIPT": base64.b64encode(b'{"ok":true}').decode("ascii"),
                    },
                    b"PK\x03\x04fake-zip-bytes",
                )

            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "22" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=http_shelf):
                    with mock.patch.object(faba_cli, "sign_x402_challenge", return_value=fake_sig):
                        rc = faba_cli.main([
                            "buy",
                            "/shelf-v1",
                            "--product-id",
                            "whole-shelf-v1",
                            "--operation-id",
                            "shelf-op-1",
                            "--out",
                            str(out_zip),
                            "--state-dir",
                            str(state_dir),
                        ])
            self.assertEqual(rc, 0)
            self.assertEqual(out_zip.read_bytes(), b"PK\x03\x04fake-zip-bytes")
            rk_file = state_dir / "keys" / "shelf-op-1.room-key.json"
            self.assertTrue(rk_file.is_file())
            self.assertEqual(stat.S_IMODE(rk_file.stat().st_mode), 0o600)
            self.assertEqual(json.loads(rk_file.read_text())["room_key"], rk_hex)

            # Tamper with the bound operation body on disk -> replay MUST refuse cleanly!
            bound_file = state_dir / "ops" / "shelf-op-1.json"
            doc = json.loads(bound_file.read_text(encoding="utf-8"))
            doc["body"]["product_id"] = "tampered-product"
            bound_file.write_text(json.dumps(doc), encoding="utf-8")
            stderr_buf = io.StringIO()
            with mock.patch("sys.stderr", stderr_buf):
                rc_tamper = faba_cli.main(["replay", "shelf-op-1", "--state-dir", str(state_dir)])
            self.assertEqual(rc_tamper, 2)
            self.assertIn("tampered", stderr_buf.getvalue().lower())

    def test_pre_settlement_400_reconciles_definitively_failed_and_unlocks_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            fake_sig = base64.b64encode(b'{"x402Version":2}').decode("ascii")

            def http_fail_400(method, path, body=None, headers=None):
                if "PAYMENT-SIGNATURE" not in (headers or {}):
                    return _mock_402_challenge(path, amount="10000")
                return 400, {"Content-Type": "application/json"}, b'{"error":"bad_request"}'

            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "33" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=http_fail_400):
                    with mock.patch.object(faba_cli, "sign_x402_challenge", return_value=fake_sig):
                        rc = faba_cli.main([
                            "buy",
                            "/stamp",
                            "--body",
                            '{"digest":"' + "a" * 64 + '","key_id":"test"}',
                            "--operation-id",
                            "stamp-bad-1",
                            "--state-dir",
                            str(state_dir),
                        ])
            self.assertEqual(rc, 1)
            ver = verify_ledger_jsonl(state_dir / "ledger.jsonl")
            self.assertTrue(ver.valid, ver.errors)
            self.assertEqual(ver.operations["stamp-bad-1"].state, STATE_DEFINITIVELY_FAILED)

            # Because stamp-bad-1 is DEFINITIVELY_FAILED (not pending), a fresh op_id IS allowed
            ledger = ReceiptLedger(state_dir / "ledger.jsonl", faba_strict_ids=True)
            res = ledger.evaluate_dispatch(
                "stamp-retry-2",
                "/stamp",
                {"digest": "a" * 64, "key_id": "test"},
                audit_decision=False,
            )
            self.assertTrue(res.allowed)
            self.assertEqual(res.decision, "ALLOW_NEW_EXECUTION")

    def test_concurrent_flock_begin_operation_allows_strictly_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "concurrent-ledger.jsonl"
            payload = {"product_id": "room-month-v1"}
            barrier = threading.Barrier(8)
            results = []
            lock = threading.Lock()

            def worker(idx: int) -> None:
                ledger = ReceiptLedger(ledger_path, faba_strict_ids=True)
                barrier.wait()
                dec, _entry = ledger.begin_operation(f"race-op-{idx}", "/room-v1", payload)
                with lock:
                    results.append(dec)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            winners = [r for r in results if r.allowed]
            blocked = [r for r in results if not r.allowed]
            self.assertEqual(len(winners), 1)
            self.assertEqual(len(blocked), 7)
            for b in blocked:
                self.assertEqual(b.decision, "DUPLICATE_PAYLOAD_WHILE_PENDING")
            ver = verify_ledger_jsonl(ledger_path)
            self.assertTrue(ver.valid, ver.errors)

    def test_network_timeout_after_sign_preserves_pending_and_blocks_double_spend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            fake_sig = base64.b64encode(b'{"x402Version":2,"net":1}').decode("ascii")

            def http_drop(method, path, body=None, headers=None):
                if "PAYMENT-SIGNATURE" not in (headers or {}):
                    return _mock_402_challenge(path, amount="1000000")
                raise OSError("connection reset after transmitting payment")

            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "44" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=http_drop):
                    with mock.patch.object(faba_cli, "sign_x402_challenge", return_value=fake_sig):
                        rc = faba_cli.main([
                            "buy",
                            "/office-v1",
                            "--product-id",
                            "office-airtime-v1",
                            "--operation-id",
                            "office-drop-1",
                            "--state-dir",
                            str(state_dir),
                        ])
            self.assertEqual(rc, 2)
            # Duplicate fresh op_id MUST be blocked while office-drop-1 outcome is unknown!
            with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "44" * 32}, clear=False):
                with mock.patch.object(faba_cli, "http_json", side_effect=AssertionError("MUST NOT DOUBLE-SPEND")):
                    rc_dup = faba_cli.main([
                        "buy",
                        "/office-v1",
                        "--product-id",
                        "office-airtime-v1",
                        "--operation-id",
                        "office-drop-2-fresh",
                        "--state-dir",
                        str(state_dir),
                    ])
            self.assertEqual(rc_dup, 2)

            # Safe replay recovers the room key when server responds 200
            rk = "d" * 64
            with mock.patch.object(
                faba_cli,
                "http_json",
                return_value=(200, {"Content-Type": "application/json", "X-Room-Key": rk}, b'{"room_id":"' + b"e" * 32 + b'"}'),
            ):
                rc_rep = faba_cli.main(["replay", "office-drop-1", "--state-dir", str(state_dir)])
            self.assertEqual(rc_rep, 0)
            self.assertEqual(
                json.loads((state_dir / "keys" / "office-drop-1.room-key.json").read_text())["room_key"],
                rk,
            )

    def test_v160_cli_trial_flag_and_new_zip_products(self) -> None:
        # 1. probe --trial and buy --trial send X-FABA-Trial: 1 without FABA_PRIVATE_KEY
        seen = []

        def fake_trial_http(method, path, body=None, headers=None):
            seen.append((method, path, dict(body or {}), dict(headers or {})))
            return (
                200,
                {"Content-Type": "application/json", "X-FABA-Trial-Remaining": "2"},
                json.dumps({"mode": "free_trial", "result": {"ok": True}}).encode("utf-8"),
            )

        env_no_key = {k: v for k, v in os.environ.items() if k != "FABA_PRIVATE_KEY"}
        with mock.patch.dict(os.environ, env_no_key, clear=True):
            with mock.patch.object(faba_cli, "http_json", side_effect=fake_trial_http):
                out1 = io.StringIO()
                with mock.patch("sys.stdout", out1):
                    rc1 = faba_cli.main(["probe", "/api/dns-tls-v1", "--trial", "--body", '{"domain":"example.com"}'])
                self.assertEqual(rc1, 0)
                self.assertIn("remaining=2", out1.getvalue())
                self.assertEqual(seen[-1][3].get("X-FABA-Trial"), "1")

                out2 = io.StringIO()
                with mock.patch("sys.stdout", out2):
                    rc2 = faba_cli.main(["buy", "/api/contact-clean-v1", "--trial", "--body", '{"contacts":[{"email":"a@example.com"}],"verify_domains":false}'])
                self.assertEqual(rc2, 0)
                self.assertEqual(seen[-1][1], "/api/contact-clean-v1")
                self.assertEqual(seen[-1][3].get("X-FABA-Trial"), "1")

            # Write-state routes & ZIP routes reject --trial cleanly without HTTP call
            for excluded in ("/api/board-post-v1", "/api/agent-gauntlet-v1", "/lumen-isle-v1"):
                err_buf = io.StringIO()
                with mock.patch.object(faba_cli, "http_json", side_effect=AssertionError("MUST NOT CALL HTTP")):
                    with mock.patch("sys.stderr", err_buf):
                        rc_ex = faba_cli.main(["probe", excluded, "--trial", "--body", "{}"])
                self.assertEqual(rc_ex, 1)
                self.assertIn("X-FABA-Trial: 1", err_buf.getvalue())

        # 2. New ZIP products (/lumen-isle-v1, /cipher-isle-v1, /abstention-lora-v1) infer product_id & save ZIP cleanly
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            fake_sig = base64.b64encode(b'{"x402Version":2,"zip":true}').decode("ascii")
            for idx, (ep, amt) in enumerate((
                ("/lumen-isle-v1", "10000"),
                ("/cipher-isle-v1", "10000"),
                ("/abstention-lora-v1", "5000000"),
            )):
                out_zip = Path(tmp) / f"{ep.lstrip('/')}.zip"
                expected_pid = ep.lstrip("/")

                def _make_zip_http(expected_amount: str, expected_id: str):
                    def _fn(method, path, body=None, headers=None):
                        self.assertEqual(body, {"product_id": expected_id})
                        if "PAYMENT-SIGNATURE" not in (headers or {}):
                            return _mock_402_challenge(path, amount=expected_amount)
                        return (
                            200,
                            {
                                "Content-Type": "application/zip",
                                "FABA-DOWNLOAD-RECEIPT": base64.b64encode(b'{"ok":true}').decode("ascii"),
                            },
                            b"PK\x03\x04" + expected_id.encode("ascii"),
                        )
                    return _fn

                with mock.patch.dict(os.environ, {"FABA_PRIVATE_KEY": "0x" + "55" * 32}, clear=False):
                    with mock.patch.object(faba_cli, "http_json", side_effect=_make_zip_http(amt, expected_pid)):
                        with mock.patch.object(faba_cli, "sign_x402_challenge", return_value=fake_sig):
                            rc_z = faba_cli.main([
                                "buy",
                                ep,
                                "--operation-id",
                                f"zip-op-{idx}",
                                "--out",
                                str(out_zip),
                                "--state-dir",
                                str(state_dir),
                            ])
                self.assertEqual(rc_z, 0)
                self.assertEqual(out_zip.read_bytes(), b"PK\x03\x04" + expected_pid.encode("ascii"))


if __name__ == "__main__":
    unittest.main()
