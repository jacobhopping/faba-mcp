import json
import subprocess
import sys
import unittest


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

        list_resp = json.loads(lines[1])
        self.assertEqual(list_resp["id"], 2)
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        expected = {
            "faba_catalog",
            "faba_probe_402",
            "faba_read_trust_log",
            "faba_room_list",
            "faba_office_send_mail",
        }
        self.assertTrue(expected.issubset(tool_names))

    def test_cli_help(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "faba_mcp_pkg.faba_cli", "--help"],
            text=True,
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertIn("catalog", proc.stdout.lower())


if __name__ == "__main__":
    unittest.main()
