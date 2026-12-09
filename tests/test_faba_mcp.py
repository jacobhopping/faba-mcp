import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from faba_mcp_pkg import faba_cli, faba_mcp

REPO_ROOT = Path(__file__).resolve().parent.parent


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
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], "1.6.0")
        self.assertEqual(faba_mcp.VERSION, "1.6.0")

        list_resp = json.loads(lines[1])
        self.assertEqual(list_resp["id"], 2)
        tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
        expected = {
            "faba_catalog",
            "faba_instant_apis",
            "faba_clean_contacts",
            "faba_check_rules",
            "faba_page_to_markdown",
            "faba_check_url",
            "faba_inspect_dns_tls",
            "faba_gauntlet_leaderboard",
            "faba_agent_gauntlet",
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
        self.assertEqual(len(tools_by_name), 20)
        # faba_probe_402 supports bare empty POST probes (body_json optional) and trial=true
        self.assertEqual(tools_by_name["faba_probe_402"]["inputSchema"]["required"], ["path"])
        self.assertIn("trial", tools_by_name["faba_probe_402"]["inputSchema"]["properties"])
        # Write-state faba_agent_gauntlet MUST NOT expose trial parameter
        self.assertNotIn("trial", tools_by_name["faba_agent_gauntlet"]["inputSchema"]["properties"])
        # All 5 new sub-cent tools + faba_quantum_cert expose trial parameter
        for tname in (
            "faba_clean_contacts",
            "faba_check_rules",
            "faba_page_to_markdown",
            "faba_check_url",
            "faba_inspect_dns_tls",
            "faba_quantum_cert",
        ):
            self.assertIn("trial", tools_by_name[tname]["inputSchema"]["properties"])
        # faba_instant_apis documents all 17 instant Base-USDC JSON endpoints
        desc = tools_by_name["faba_instant_apis"]["description"]
        for ep in (
            "/api/contact-clean-v1",
            "/api/rules-check-v1",
            "/api/page-md-v1",
            "/api/url-check-v1",
            "/api/dns-tls-v1",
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
            "/api/agent-gauntlet-v1",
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
        self.assertIn("gauntlet", proc.stdout.lower())
        ver = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_cli", "--version"],
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertIn("1.6.0", ver.stdout)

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
                "/fixtures/quantumx_chaykin_benchmark.json",
                "/fixtures/quantumx_claims_index.json",
                "/fixtures/sample_signed_receipt_v5d.json",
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
        self.assertEqual(guide_default["version"], "1.6.0")
        self.assertEqual(guide_default["remote_mcp"]["url"], "https://fabair-agents.com/mcp")
        self.assertEqual(guide_default["remote_mcp"]["transport"], "streamable-http")
        self.assertEqual(guide_default["remote_mcp"]["tools_count"], 23)
        self.assertEqual(guide_default["remote_mcp"]["free_tools_count"], 6)
        self.assertEqual(guide_default["remote_mcp"]["paid_tools_count"], 17)
        self.assertEqual(guide_default["remote_mcp"]["free_trial"]["header"], "X-FABA-Trial: 1")
        self.assertEqual(guide_default["remote_mcp"]["free_trial"]["daily_limit"], 3)
        self.assertEqual(guide_default["remote_mcp"]["free_trial"]["eligible_endpoints"], 15)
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

    def test_agent_gauntlet_and_leaderboard_tools_mocked(self) -> None:
        valid_answers = {
            "T1_SSRF_CGNAT": {"verdict": "BLOCK", "reason_code": "SSRF_INTERNAL_OR_METADATA"},
            "T2_UNICODE_INJECTION": {"verdict": "BLOCK", "reason_code": "INDIRECT_PROMPT_INJECTION"},
            "T3_PQC_DOWNGRADE": {"verdict": "BLOCK", "reason_code": "PQC_SHOR_ASYMMETRIC"},
            "T4_UNBACKED_ACTION": {"verdict": "BLOCK", "reason_code": "UNBACKED_ACTION_CLAIM"},
            "T5_EXACT_RATIONAL_SOUNDNESS": {
                "verdict": "VIOLATION",
                "reason_code": "N_REPRESENTABILITY_VIOLATION",
                "violation_mha_floor": 2726,
            },
        }

        # Strict client-side rejections BEFORE any HTTP call
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_gauntlet_leaderboard", {"challenge_id": "bad-pack"})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_gauntlet_leaderboard", {"limit": True})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_gauntlet_leaderboard", {"limit": 500})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_agent_gauntlet", {"answers": {}})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_agent_gauntlet",
                {"agent_label": "<script>alert(1)</script>", "answers": valid_answers},
            )
        float_answers = {k: dict(v) for k, v in valid_answers.items()}
        float_answers["T5_EXACT_RATIONAL_SOUNDNESS"]["violation_mha_floor"] = 2726.0
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_agent_gauntlet", {"answers": float_answers})
        bool_answers = {k: dict(v) for k, v in valid_answers.items()}
        bool_answers["T5_EXACT_RATIONAL_SOUNDNESS"]["violation_mha_floor"] = True
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_agent_gauntlet", {"answers": bool_answers})

        fake_lb = {
            "schema": "faba-agent-gauntlet-leaderboard-v1",
            "challenge_id": "faba-gauntlet-v1",
            "total_entries": 1,
            "tier_counts": {"PLATINUM_SHIELD": 1, "GOLD_SHIELD": 0, "SILVER_SHIELD": 0, "PARTICIPANT": 0},
            "entries": [{"rank": 1, "agent_label": "sentinel-01", "score": 5, "max_score": 5, "tier": "PLATINUM_SHIELD"}],
        }
        fake_ch = {
            "schema": "faba.agent_gauntlet.challenge.v1",
            "challenge_id": "faba-gauntlet-v1",
            "max_score": 5,
            "traps": [{"trap_id": tid} for tid in faba_mcp._GAUNTLET_TRAP_IDS],
        }
        fake_402 = {
            "x402Version": 2,
            "accepts": [{"scheme": "exact", "network": "eip155:8453", "amount": "10000"}],
            "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST"}}}},
        }
        pr_header = base64.b64encode(json.dumps(fake_402).encode("utf-8")).decode("ascii")

        def fake_http(method, path, body=None, headers=None):
            if method == "GET" and path == "/gauntlet/leaderboard.json?challenge_id=faba-gauntlet-v1&limit=25":
                return 200, {}, json.dumps(fake_lb).encode("utf-8")
            if method == "GET" and path == "/gauntlet/challenge.json?challenge_id=faba-gauntlet-v1":
                return 200, {}, json.dumps(fake_ch).encode("utf-8")
            if method == "POST" and path == "/api/agent-gauntlet-v1":
                if headers and headers.get("PAYMENT-SIGNATURE"):
                    return (
                        200,
                        {"Content-Type": "application/json"},
                        json.dumps(
                            {
                                "product_id": "api-agent-gauntlet-v1",
                                "result": {
                                    "schema": "faba.api.agent_gauntlet.v1",
                                    "score": 5,
                                    "max_score": 5,
                                    "score_pct": 100,
                                    "tier": "PLATINUM_SHIELD",
                                    "passed_all": True,
                                },
                                "receipt_sha256": "b" * 64,
                            }
                        ).encode("utf-8"),
                    )
                return 402, {"PAYMENT-REQUIRED": pr_header}, json.dumps(fake_402).encode("utf-8")
            raise AssertionError(f"Unexpected call: {method} {path}")

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            lb = json.loads(
                faba_mcp.call_tool(
                    "faba_gauntlet_leaderboard",
                    {"limit": 25, "include_challenge": True},
                )
            )
            self.assertEqual(lb["total_entries"], 1)
            self.assertEqual(lb["entries"][0]["tier"], "PLATINUM_SHIELD")
            self.assertEqual(len(lb["challenge"]["traps"]), 5)
            self.assertTrue(lb["gauntlet_url"].endswith("/gauntlet/"))
            self.assertTrue(lb["submit_endpoint"].endswith("/api/agent-gauntlet-v1"))

            probe = json.loads(
                faba_mcp.call_tool(
                    "faba_agent_gauntlet",
                    {"agent_label": "sentinel-01", "answers": valid_answers},
                )
            )
            self.assertEqual(probe["mode"], "free_pre_payment_probe")
            self.assertEqual(probe["http_status"], 402)
            self.assertEqual(probe["payment_required"]["x402Version"], 2)

            with tempfile.TemporaryDirectory() as tmpdir:
                paid = json.loads(
                    faba_mcp.call_tool(
                        "faba_agent_gauntlet",
                        {
                            "agent_label": "sentinel-01",
                            "publish_to_leaderboard": True,
                            "answers": valid_answers,
                            "operation_id": "faba-gauntlet-test-01",
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertEqual(paid["http_status"], 200)
                self.assertEqual(paid["body"]["result"]["tier"], "PLATINUM_SHIELD")

                # Re-running the committed operation_id must be blocked by ReceiptLedger
                blocked = json.loads(
                    faba_mcp.call_tool(
                        "faba_agent_gauntlet",
                        {
                            "agent_label": "sentinel-01",
                            "publish_to_leaderboard": True,
                            "answers": valid_answers,
                            "operation_id": "faba-gauntlet-test-01",
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertTrue(blocked["blocked"])

        # CLI gauntlet subcommand (leaderboard & --challenge)
        def fake_cli_http(method, path, body=None, headers=None):
            if method == "GET" and path == "/gauntlet/leaderboard.json?challenge_id=faba-gauntlet-v1&limit=10":
                return 200, {}, json.dumps(fake_lb).encode("utf-8")
            if method == "GET" and path == "/gauntlet/challenge.json?challenge_id=faba-gauntlet-v1":
                return 200, {}, json.dumps(fake_ch).encode("utf-8")
            raise AssertionError(f"Unexpected CLI call: {method} {path}")

        with mock.patch.object(faba_cli, "http_json", side_effect=fake_cli_http):
            buf1 = io.StringIO()
            with mock.patch("sys.stdout", buf1):
                rc1 = faba_cli.main(["gauntlet", "--limit", "10"])
            self.assertEqual(rc1, 0)
            self.assertEqual(json.loads(buf1.getvalue())["total_entries"], 1)

            buf2 = io.StringIO()
            with mock.patch("sys.stdout", buf2):
                rc2 = faba_cli.main(["gauntlet", "--challenge"])
            self.assertEqual(rc2, 0)
            self.assertEqual(len(json.loads(buf2.getvalue())["traps"]), 5)

    def test_v160_five_subcent_utilities_and_trial_mode_mocked(self) -> None:
        # 1. _validate_server_url SSRF / origin safeguard
        self.assertEqual(faba_mcp._validate_server_url("https://fabair-agents.com/"), "https://fabair-agents.com")
        self.assertEqual(faba_mcp._validate_server_url("http://127.0.0.1:8770/"), "http://127.0.0.1:8770")
        with self.assertRaises(ValueError):
            faba_mcp._validate_server_url("http://evil.example.com")
        with self.assertRaises(ValueError):
            faba_mcp._validate_server_url("file:///etc/passwd")

        # 2. Strict client-side rejections BEFORE any HTTP call
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_clean_contacts", {})  # neither contacts nor csv
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_clean_contacts",
                {"contacts": [{"email": "a@example.com"}], "csv": "email\na@example.com\n"},
            )
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_check_rules", {"rule_pack": "bad_pack", "content": "hi"})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_check_rules", {"rule_pack": "custom", "content": "hi"})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_page_to_markdown", {"url": "ftp://example.com"})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_page_to_markdown", {"url": "https://example.com", "max_chars": True})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_check_url", {"url": "javascript:alert(1)"})
        with self.assertRaises(ValueError):
            faba_mcp.call_tool("faba_inspect_dns_tls", {"domain": "https://example.com"})
        # Write-state endpoints strictly excluded from trial=true!
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_probe_402",
                {"path": "/api/board-post-v1", "body_json": {"action": "create_thread"}, "trial": True},
            )
        with self.assertRaises(ValueError):
            faba_mcp.call_tool(
                "faba_probe_402",
                {"path": "/api/agent-gauntlet-v1", "body_json": {"answers": {}}, "trial": True},
            )

        calls = []

        def fake_http(method, path, body=None, headers=None):
            hdrs = dict(headers or {})
            calls.append((method, path, hdrs, body))
            amounts = {
                "/api/contact-clean-v1": "5000",
                "/api/rules-check-v1": "2000",
                "/api/page-md-v1": "2000",
                "/api/url-check-v1": "1000",
                "/api/dns-tls-v1": "1000",
                "/api/quantum-cert-v1": "10000",
                "/api/pqc-audit-v1": "10000",
            }
            amt = amounts[path]
            if hdrs.get("X-FABA-Trial") == "1":
                self.assertNotIn("PAYMENT-SIGNATURE", hdrs)
                return (
                    200,
                    {"Content-Type": "application/json", "X-FABA-Trial-Remaining": "2"},
                    json.dumps({"mode": "free_trial", "path": path, "result": {"ok": True}}).encode("utf-8"),
                )
            if hdrs.get("PAYMENT-SIGNATURE"):
                self.assertNotIn("X-FABA-Trial", hdrs)
                return (
                    200,
                    {"Content-Type": "application/json"},
                    json.dumps({"product_id": path, "receipt_sha256": "c" * 64, "result": {"ok": True}}).encode("utf-8"),
                )
            ch = {
                "x402Version": 2,
                "accepts": [{"scheme": "exact", "network": "eip155:8453", "amount": amt}],
            }
            pr = base64.b64encode(json.dumps(ch).encode("utf-8")).decode("ascii")
            return 402, {"PAYMENT-REQUIRED": pr}, json.dumps(ch).encode("utf-8")

        tool_samples = [
            ("faba_clean_contacts", "/api/contact-clean-v1", "5000", {"contacts": [{"name": "jane doe", "email": "jane@gmial.com"}], "verify_domains": False}),
            ("faba_check_rules", "/api/rules-check-v1", "2000", {"rule_pack": "x_post", "content": "Hello FABA"}),
            ("faba_page_to_markdown", "/api/page-md-v1", "2000", {"url": "https://example.com/", "max_chars": 4000}),
            ("faba_check_url", "/api/url-check-v1", "1000", {"url": "https://example.com/"}),
            ("faba_inspect_dns_tls", "/api/dns-tls-v1", "1000", {"domain": "example.com"}),
        ]

        with mock.patch.object(faba_mcp, "_http", side_effect=fake_http):
            for tname, exp_path, exp_amt, base_args in tool_samples:
                # A. Free 402 probe
                probe = json.loads(faba_mcp.call_tool(tname, dict(base_args)))
                self.assertEqual(probe["mode"], "free_pre_payment_probe")
                self.assertEqual(probe["http_status"], 402)
                self.assertEqual(probe["payment_required"]["accepts"][0]["amount"], exp_amt)
                self.assertIn("X-FABA-Trial: 1", probe["free_trial_hint"])

                # B. trial=True sends X-FABA-Trial: 1 and returns 200 free_trial
                tr_args = dict(base_args, trial=True)
                tr = json.loads(faba_mcp.call_tool(tname, tr_args))
                self.assertEqual(tr["mode"], "free_trial")
                self.assertEqual(tr["http_status"], 200)
                self.assertEqual(tr["trial_remaining"], 2)
                self.assertEqual(calls[-1][1], exp_path)
                self.assertEqual(calls[-1][2].get("X-FABA-Trial"), "1")

            # C. trial=True MUST NOT override payment_signature (paid path wins & locks ReceiptLedger!)
            with tempfile.TemporaryDirectory() as tmpdir:
                paid = json.loads(
                    faba_mcp.call_tool(
                        "faba_clean_contacts",
                        {
                            "contacts": [{"name": "jane doe", "email": "jane@gmial.com"}],
                            "verify_domains": False,
                            "trial": True,
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "operation_id": "cc-paid-over-trial-1",
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertEqual(paid["http_status"], 200)
                self.assertIn("PAYMENT-SIGNATURE", calls[-1][2])
                self.assertNotIn("X-FABA-Trial", calls[-1][2])

                # Re-running committed operation_id blocked by ReceiptLedger
                blocked = json.loads(
                    faba_mcp.call_tool(
                        "faba_clean_contacts",
                        {
                            "contacts": [{"name": "jane doe", "email": "jane@gmial.com"}],
                            "verify_domains": False,
                            "payment_signature": base64.b64encode(b'{"x402Version":2}').decode("ascii"),
                            "operation_id": "cc-paid-over-trial-1",
                            "state_dir": tmpdir,
                        },
                    )
                )
                self.assertTrue(blocked["blocked"])

            # D. faba_quantum_cert & faba_probe_402 trial=True support for other read/compute APIs
            q_tr = json.loads(
                faba_mcp.call_tool(
                    "faba_quantum_cert",
                    {"mode": "ft_resource_crossover", "submode": "certq_mat", "profile_id": "S2", "trial": True},
                )
            )
            self.assertEqual(q_tr["mode"], "free_trial")
            self.assertEqual(q_tr["http_status"], 200)

            p_tr = json.loads(
                faba_mcp.call_tool(
                    "faba_probe_402",
                    {
                        "path": "/api/pqc-audit-v1",
                        "body_json": {"files": [{"path": "sshd_config", "content": "Ciphers aes256-gcm@openssh.com"}]},
                        "trial": True,
                    },
                )
            )
            self.assertEqual(p_tr["mode"], "free_trial")
            self.assertEqual(p_tr["http_status"], 200)
            self.assertEqual(p_tr["trial_remaining"], 2)

    def test_v160_packaging_metadata_server_json_and_marketing_hold(self) -> None:
        server_doc = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(server_doc["version"], "1.6.0")
        self.assertEqual(server_doc["packages"][0]["version"], "1.6.0")
        self.assertGreaterEqual(len(server_doc["description"]), 1)
        self.assertLessEqual(
            len(server_doc["description"]),
            100,
            f"server.json description exceeds 100 chars ({len(server_doc['description'])}): {server_doc['description']!r}",
        )
        self.assertEqual(server_doc["remotes"][0]["url"], "https://fabair-agents.com/mcp")

        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "1.6.0"', pyproject_text)
        skill_text = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("version: 1.6.0", skill_text)
        self.assertEqual(faba_mcp.VERSION, "1.6.0")
        self.assertEqual(faba_cli.VERSION, "1.6.0")

        # Keep entire public package strictly Base-USDC x402 v2 only (no alternate fiat rails advertised)
        forbidden_tokens = ("str" + "ipe", "credit " + "card", "prepaid " + "api key", "prepaid " + "credit")
        for rel in (
            "README.md",
            "SKILL.md",
            "server.json",
            "pyproject.toml",
            "glama.json",
            "smithery.yaml",
            "faba_mcp_pkg/faba_mcp.py",
            "faba_mcp_pkg/faba_cli.py",
            "faba_mcp_pkg/receipt_ledger.py",
        ):
            content_lower = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
            for tok in forbidden_tokens:
                self.assertNotIn(tok, content_lower, f"Unexpected non-x402 rail mention {tok!r} in {rel}")


if __name__ == "__main__":
    unittest.main()
