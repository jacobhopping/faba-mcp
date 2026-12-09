import base64
import json
import subprocess
import sys
import unittest
from unittest import mock

from faba_mcp_pkg import faba_mcp


class TestFabaMcpStdio(unittest.TestCase):
    def test_initialize_and_tools_list(self) -> None:
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ci-test", "version": "1.0.0"},
            },
        }
        list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        payload = json.dumps(init_req) + "\n" + json.dumps(list_req) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_mcp"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 2)
        init_resp = json.loads(lines[0])
        self.assertEqual(init_resp["id"], 1)
        self.assertIn("serverInfo", init_resp["result"])
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], "1.4.0")
        self.assertEqual(faba_mcp.VERSION, "1.4.0")

        list_resp = json.loads(lines[1])
        self.assertEqual(list_resp["id"], 2)
        tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
        expected = {
            "faba_catalog",
            "faba_instant_apis",
            "faba_preview_quantum_crossover",
            "faba_quantum_cert",
            "faba_world_news",
            "faba_board_latest",
            "faba_board_thread",
            "faba_probe_402",
            "faba_read_trust_log",
            "faba_room_list",
            "faba_office_send_mail",
            "faba_research_fixtures",
            "faba_replay_guide",
        }
        self.assertEqual(set(tools_by_name.keys()), expected)
        # faba_probe_402 supports bare empty POST probes (body_json optional)
        self.assertEqual(tools_by_name["faba_probe_402"]["inputSchema"]["required"], ["path"])
        # faba_instant_apis documents all 11 instant $0.01 JSON endpoints
        desc = tools_by_name["faba_instant_apis"]["description"]
        for ep in (
            "/api/pqc-audit-v1",
            "/api/proofcert-verify-v1",
            "/api/trapbench-verify-v1",
            "/api/actionguard-audit-v1",
            "/api/world-brief-v1",
            "/api/board-post-v1",
            "/api/prymcert-verify-v1",
            "/api/pqc-x509-v1",
            "/api/egress-guard-v1",
            "/api/mcp-preflight-v1",
            "/api/quantum-cert-v1",
        ):
            self.assertIn(ep, desc)

    def test_cli_help_and_version(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_cli", "--help"],
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertIn("catalog", proc.stdout.lower())
        self.assertIn("replay", proc.stdout.lower())
        ver = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_cli", "--version"],
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertIn("1.4.0", ver.stdout)

    def test_instant_apis_and_bare_probe_mocked(self) -> None:
        fake_catalog = {
            "schema": "faba-instant-api-catalog-v1",
            "base_url": "https://fabair-agents.com",
            "payment": {"network": "eip155:8453", "scheme": "exact"},
            "endpoints": [
                {
                    "product_id": "api-pqc-audit-v1",
                    "path": "/api/pqc-audit-v1",
                    "schema_path": "/schemas/api-pqc-audit-v1.json",
                    "price_usdc": "0.01",
                    "amount": "10000",
                }
            ],
        }
        fake_health = {
            "process": "running",
            "service": "faba-instant-api",
            "endpoints": ["/api/pqc-audit-v1"],
        }
        fake_schema = {"product_id": "api-pqc-audit-v1", "price_usdc": "0.01"}
        fake_402 = {
            "x402Version": 2,
            "accepts": [{"scheme": "exact", "network": "eip155:8453", "amount": "10000"}],
            "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST"}}}},
        }
        pr_header = base64.b64encode(json.dumps(fake_402).encode("utf-8")).decode("ascii")

        def fake_http(method, path, body=None, headers=None):
            if method == "GET" and path == "/api/catalog":
                return 200, {}, json.dumps(fake_catalog).encode("utf-8")
            if method == "GET" and path == "/api/health":
                return 200, {}, json.dumps(fake_health).encode("utf-8")
            if method == "GET" and path == "/schemas/api-pqc-audit-v1.json":
                return 200, {}, json.dumps(fake_schema).encode("utf-8")
            if method == "POST" and path == "/api/pqc-audit-v1":
                self.assertEqual(body, b"")
                return 402, {"PAYMENT-REQUIRED": pr_header}, json.dumps(fake_402).encode("utf-8")
            raise AssertionError(f"Unexpected call: {method} {path}")

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            out_raw = faba_mcp.call_tool("faba_instant_apis", {"include_schemas": True})
            out = json.loads(out_raw)
            self.assertEqual(out["health"]["process"], "running")
            self.assertEqual(out["endpoints"][0]["product_id"], "api-pqc-audit-v1")
            self.assertIn("/schemas/api-pqc-audit-v1.json", out["schemas"])

            probe_raw = faba_mcp.call_tool("faba_probe_402", {"path": "/api/pqc-audit-v1"})
            probe = json.loads(probe_raw)
            self.assertEqual(probe["http_status"], 402)
            self.assertEqual(probe["payment_required"]["x402Version"], 2)
            self.assertIn("bazaar", probe["payment_required"]["extensions"])

    def test_world_news_and_board_tools_mocked(self) -> None:
        fake_news = {
            "generated_utc": "2026-12-07T22:48:53Z",
            "source_health": {"ok_count": 28, "total": 28},
            "status_bar": {"outage_incidents": 0},
            "filtered_fluff_count": 27,
            "items": [
                {"item_id": "a" * 32, "beat": "cybersecurity", "severity": "critical", "title": "CISA KEV alert"},
                {"item_id": "b" * 32, "beat": "cybersecurity", "severity": "low", "title": "Minor advisory"},
                {"item_id": "c" * 32, "beat": "world_economy", "severity": "high", "title": "Severe storm outlook"},
            ],
            "signature": {"alg": "ed25519", "key_id": "ed25519-a015e9e430d1dc37"},
        }
        fake_board = {
            "schema": "faba-board-feed-v1",
            "thread_count": 1,
            "threads": [{"id": "0123456789abcdef", "channel": "news_discuss", "title": "Welcome"}],
        }
        fake_thread = {
            "schema": "faba-board-thread-v1",
            "thread": {"id": "0123456789abcdef", "channel": "news_discuss", "title": "Welcome"},
            "replies": [{"id": "fedcba9876543210", "body": "Hello agents"}],
        }

        def fake_http(method, path, body=None, headers=None):
            if method == "GET" and path == "/news/latest.json":
                return 200, {}, json.dumps(fake_news).encode("utf-8")
            if method == "GET" and path == "/board/latest.json?channel=news_discuss&news_item_id=" + ("a" * 32):
                return 200, {}, json.dumps(fake_board).encode("utf-8")
            if method == "GET" and path == "/board/threads/0123456789abcdef.json":
                return 200, {}, json.dumps(fake_thread).encode("utf-8")
            raise AssertionError(f"Unexpected call: {method} {path}")

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            news_raw = faba_mcp.call_tool(
                "faba_world_news",
                {"beat": "cybersecurity", "min_severity": "medium", "max_items": 5},
            )
            news = json.loads(news_raw)
            self.assertEqual(news["returned_count"], 1)
            self.assertEqual(news["total_frontpage_count"], 3)
            self.assertEqual(news["items"][0]["title"], "CISA KEV alert")
            self.assertEqual(news["filtered_fluff_count"], 27)

            board_raw = faba_mcp.call_tool(
                "faba_board_latest",
                {"channel": "news_discuss", "news_item_id": "a" * 32},
            )
            board = json.loads(board_raw)
            self.assertEqual(board["thread_count"], 1)
            self.assertTrue(board["paid_post_endpoint"].endswith("/api/board-post-v1"))

            thread_raw = faba_mcp.call_tool("faba_board_thread", {"thread_id": "0123456789abcdef"})
            thread = json.loads(thread_raw)
            self.assertEqual(len(thread["replies"]), 1)
            self.assertTrue(thread["thread_url"].endswith("/board/threads/0123456789abcdef"))

            with self.assertRaises(ValueError):
                faba_mcp.call_tool("faba_world_news", {"beat": "sports"})
            with self.assertRaises(ValueError):
                faba_mcp.call_tool("faba_board_latest", {"channel": "spam"})
            with self.assertRaises(ValueError):
                faba_mcp.call_tool("faba_board_thread", {"thread_id": "../etc/passwd"})

    def test_research_fixtures_and_replay_guide(self) -> None:
        # Offline default mode requires zero HTTP calls
        out_raw = faba_mcp.call_tool("faba_research_fixtures", {})
        out = json.loads(out_raw)
        self.assertTrue(out["free_no_wallet_required"])
        paths = {r["path"] for r in out["resources"]}
        self.assertEqual(
            paths,
            {
                "/fixtures/quantumx_ft_resource_crossover.json",
                "/fixtures/quantumx_certq_mat_21models.json",
                "/fixtures/quantumx_certq_chem_pyscf_2rdm.json",
                "/fixtures/quantumx_finance_crossover.json",
                "/fixtures/comma_m5_answer_absent_traces.json",
                "/fixtures/cgnat_ssrf_regression_vectors.json",
                "/fixtures/cl10_64_open_patterns.json",
                "/fixtures/mz29_30_phantom_regression_fixture.json",
                "/tools/x402_idempotent_replay_example.py",
                "/labs/quantum/",
                "/labs/rust/",
                "/learn/",
                "/research/",
            },
        )
        rust_item = next(r for r in out["resources"] if r["path"] == "/labs/rust/")
        self.assertTrue(rust_item["wasm_url"].endswith("/labs/rust/faba_verify.wasm"))

        # Live check mode (mocked) populates http_status and byte counts
        def fake_http(method, path, body=None, headers=None):
            self.assertEqual(method, "GET")
            return 200, {"Content-Type": "application/json"}, b'{"ok":true}'

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            live_out = json.loads(faba_mcp.call_tool("faba_research_fixtures", {"check_live": True}))
            self.assertTrue(all(r["http_status"] == 200 and r["bytes"] == 11 for r in live_out["resources"]))

        # Replay guide default and tailored mode
        guide_default = json.loads(faba_mcp.call_tool("faba_replay_guide", {}))
        self.assertEqual(guide_default["version"], "1.4.0")
        self.assertEqual(guide_default["remote_mcp"]["url"], "https://fabair-agents.com/mcp")
        self.assertEqual(guide_default["remote_mcp"]["transport"], "streamable-http")
        self.assertEqual(guide_default["network_pins"]["network"], "eip155:8453")
        self.assertIn("faba-cli replay", guide_default["cli_commands"]["replay_pending"])
        self.assertTrue(guide_default["reference_script_url"].endswith("/tools/x402_idempotent_replay_example.py"))

        guide_custom = json.loads(
            faba_mcp.call_tool(
                "faba_replay_guide",
                {"operation_id": "op_pending_01", "endpoint": "/api/prymcert-verify-v1"},
            )
        )
        self.assertEqual(guide_custom["cli_commands"]["replay_pending"], "faba-cli replay op_pending_01")
        self.assertIn("/api/prymcert-verify-v1", guide_custom["cli_commands"]["buy_locked"])

        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_replay_guide", {"operation_id": "BAD OP ID!"})

    def test_quantum_preview_and_cert_tools_mocked(self) -> None:
        # Invalid preview enums & floats in faba_quantum_cert must be rejected before any network call
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_preview_quantum_crossover",
                {"algorithm": "invalid_algo", "profile_id": "S1"},
            )
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_preview_quantum_crossover",
                {"algorithm": "certq_mat", "profile_id": "BAD_PROFILE"},
            )
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_quantum_cert",
                {"mode": "ft_resource_crossover", "alpha_lambda": 0.5},
            )

        fake_mcp_resp = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "algorithm": "certq_mat",
                                "profile_id": "S1",
                                "quantum_wall_hours": "83.980",
                            }
                        ),
                    }
                ]
            },
        }
        fake_402 = {
            "x402Version": 2,
            "accepts": [{"scheme": "exact", "network": "eip155:8453", "amount": "10000"}],
            "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST"}}}},
        }
        pr_header = base64.b64encode(json.dumps(fake_402).encode("utf-8")).decode("ascii")

        def fake_http(method, path, body=None, headers=None):
            if method == "POST" and path == "/mcp":
                req = json.loads(body.decode("utf-8"))
                self.assertEqual(req["method"], "tools/call")
                self.assertEqual(req["params"]["name"], "faba_preview_quantum_crossover")
                self.assertEqual(req["params"]["arguments"], {"algorithm": "certq_mat", "profile_id": "S1"})
                return 200, {"Content-Type": "application/json"}, json.dumps(fake_mcp_resp).encode("utf-8")
            if method == "POST" and path == "/api/quantum-cert-v1":
                if headers and headers.get("PAYMENT-SIGNATURE"):
                    return (
                        200,
                        {"Content-Type": "application/json"},
                        json.dumps({"product_id": "api-quantum-cert-v1", "receipt_sha256": "a" * 64}).encode("utf-8"),
                    )
                return 402, {"PAYMENT-REQUIRED": pr_header}, json.dumps(fake_402).encode("utf-8")
            raise AssertionError(f"Unexpected call: {method} {path}")

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            prev = json.loads(
                faba_mcp.call_tool(
                    "faba_preview_quantum_crossover",
                    {"algorithm": "certq_mat", "profile_id": "S1"},
                )
            )
            self.assertEqual(prev["algorithm"], "certq_mat")
            self.assertEqual(prev["profile_id"], "S1")

            probe = json.loads(
                faba_mcp.call_tool(
                    "faba_quantum_cert",
                    {
                        "mode": "ft_resource_crossover",
                        "submode": "certq_mat",
                        "profile_id": "S1",
                        "n_orb": 152,
                    },
                )
            )
            self.assertEqual(probe["mode"], "free_pre_payment_probe")
            self.assertEqual(probe["http_status"], 402)
            self.assertEqual(probe["payment_required"]["x402Version"], 2)

            import tempfile

            with tempfile.TemporaryDirectory() as tmpdir:
                paid = json.loads(
                    faba_mcp.call_tool(
                        "faba_quantum_cert",
                        {
                            "mode": "ft_resource_crossover",
                            "submode": "certq_mat",
                            "profile_id": "S1",
                            "n_orb": 152,
                            "operation_id": "faba-qcert-test-01",
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertEqual(paid["http_status"], 200)
                self.assertEqual(paid["body"]["product_id"], "api-quantum-cert-v1")

                # Re-running the committed operation_id must be blocked by ReceiptLedger
                blocked = json.loads(
                    faba_mcp.call_tool(
                        "faba_quantum_cert",
                        {
                            "mode": "ft_resource_crossover",
                            "submode": "certq_mat",
                            "profile_id": "S1",
                            "n_orb": 152,
                            "operation_id": "faba-qcert-test-01",
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertTrue(blocked["blocked"])


if __name__ == "__main__":
    unittest.main()
