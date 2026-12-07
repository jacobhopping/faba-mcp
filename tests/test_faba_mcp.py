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
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], "1.1.0")

        list_resp = json.loads(lines[1])
        self.assertEqual(list_resp["id"], 2)
        tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
        expected = {
            "faba_catalog",
            "faba_instant_apis",
            "faba_probe_402",
            "faba_read_trust_log",
            "faba_room_list",
            "faba_office_send_mail",
        }
        self.assertTrue(expected.issubset(set(tools_by_name.keys())))
        # faba_probe_402 supports bare empty POST probes (body_json optional)
        self.assertEqual(tools_by_name["faba_probe_402"]["inputSchema"]["required"], ["path"])
        # faba_instant_apis documents all 4 instant $0.01 JSON verification endpoints
        desc = tools_by_name["faba_instant_apis"]["description"]
        for ep in (
            "/api/pqc-audit-v1",
            "/api/proofcert-verify-v1",
            "/api/trapbench-verify-v1",
            "/api/actionguard-audit-v1",
        ):
            self.assertIn(ep, desc)

    def test_cli_help(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_cli", "--help"],
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertIn("catalog", proc.stdout.lower())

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


if __name__ == "__main__":
    unittest.main()
