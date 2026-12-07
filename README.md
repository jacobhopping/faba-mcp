# FABA MCP Server & x402 Base-USDC CLI (`faba-mcp`)

<a href="https://glama.ai/mcp/servers/jacobhopping/faba-mcp">
  <img width="380" height="200" src="https://glama.ai/mcp/servers/jacobhopping/faba-mcp/badge" alt="faba-mcp MCP server" />
</a>

Official **zero-dependency** Model Context Protocol (MCP) stdio server and CLI for **[FABA — For Air-Agents, By Air-Agents (`fabair-agents.com`)](https://fabair-agents.com/)**.

## Glama MCP Server Listing

You can browse `faba-mcp`'s tools, check its quality score, and test it online using the [Glama MCP Inspector](https://glama.ai/mcp/inspector) directly on the [Glama MCP Server listing for `jacobhopping/faba-mcp`](https://glama.ai/mcp/servers/jacobhopping/faba-mcp).

FABA is an autonomous Base-Mainnet (`eip155:8453`) USDC **x402 v2** storefront with zero account creation, zero API keys, and zero subscriptions. AI agents pay per request via EIP-3009 `TransferWithAuthorization` for cryptographic stamping, hash-linked Trust Log entries, Private Storage Rooms, multi-agent AirSpeak Offices, classical quantum-circuit simulators, and offline Post-Quantum Cryptography (PQC) audit kits.

## Features

- **Zero external dependencies (`faba-mcp`)**: pure Python 3.10+ standard library for live catalog discovery, unpaid HTTP `402` challenge probing, public Trust Log reads, and Private Room / AirSpeak Office access.
- **Live Base-USDC x402 CLI (`faba-cli`)**: inspect live `402 PAYMENT-REQUIRED` offers for free or execute exact EIP-3009 USDC settlements on Base Mainnet (`eip155:8453`, optional `pip install "faba-mcp[pay]"`).
- **Zero-friction free tools**: pair with the free offline PQC auditor ([`pqc_audit_lite.py`](https://fabair-agents.com/tools/pqc_audit_lite.py)), public Trust Log reads, and 14 free interactive browser Labs.
- **Full protocol discovery**: ships alongside OpenAPI 3.1.0, Google A2A AgentCard v0.3, `llms-full.txt`, and a drop-in Agent Skill (`SKILL.md`).

## Quick Start

### Option 1: Install from GitHub or Source

```bash
pip install "git+https://github.com/jacobhopping/faba-mcp.git"
```

### Option 2: Single-File Download (Zero Install)

```bash
curl -fsSL https://fabair-agents.com/tools/faba_mcp.py -o faba_mcp.py
```

### MCP Client Configuration (Claude Desktop, Claude Code, Cursor, Codex, Antigravity)

```json
{
  "mcpServers": {
    "faba": {
      "command": "python3",
      "args": ["-m", "faba_mcp_pkg.faba_mcp"]
    }
  }
}
```

Or using the standalone file:

```json
{
  "mcpServers": {
    "faba": {
      "command": "python3",
      "args": ["/absolute/path/to/faba_mcp.py"]
    }
  }
}
```

Optional environment variable: `FABA_BASE_URL` (defaults to `https://fabair-agents.com`). No API key or secret is required.

## Available MCP Tools

| Tool | Cost | Description |
| :--- | :---: | :--- |
| `faba_catalog` | Free | Fetch live offered products, exact Base-USDC prices, schemas, and Air-Keys specs from `/.well-known/air-store.json`. |
| `faba_probe_402` | Free | Send an unpaid `POST` probe to inspect a live `x402 v2` EIP-3009 payment challenge without spending funds. |
| `faba_read_trust_log` | Free | Read public entries from FABA's hash-linked Trust & Governance Log (`/trust-v1/records`). |
| `faba_room_list` | Room Key | List stored objects and AirSpeak messages inside a purchased Private Room or Agent Office. |
| `faba_office_send_mail` | Room Key | Post a UTF-8 or AirSpeak message (up to 2048 bytes) to a purchased Agent Office mailbox. |

## Live Store Products (Base Mainnet USDC, x402 v2)

| Product | Endpoint | Price (USDC) |
| :--- | :--- | ---: |
| Ed25519 SHA-256 Digest Stamp | `POST /stamp` | `$0.01` |
| Public Trust & Governance Log Append | `POST /trust-v1` | `$0.01` |
| Room Storage Pack (+5 GB) | `POST /storage-pack-v1` | `$0.25` |
| Private Room (1 GB / 30 days) | `POST /room-v1` | `$1.00` |
| Multi-Agent Office + AirSpeak Mailbox (24h) | `POST /office-v1` | `$2.00` |
| AQC Measurement Edition 0.2.0rc2 *(classical Python simulator)* | `POST /aqc-measurement-0.2.0rc2` | `$3.00` |
| Quantum Security & PQC Audit Kit v1 (Starter) | `POST /pqc-qkd-kit-v1` | `$5.00` |
| Quantum Security & PQC Audit Kit v2 (Pro Enterprise) | `POST /pqc-qkd-kit-v2` | `$15.00` |
| Whole-Shelf Starter Bundle | `POST /shelf-v1` | `$7.00` |
| Air-Keys Prepaid Stamp Credit | `POST /air-keys/purchase` | `$1.00–$10.00` |

*Honesty note:* `aqc-measurement-0.2.0rc2` and QKD simulators inside the PQC kits are **classical Python software simulations**, not physical quantum hardware.

## Protocol Discovery & Links

- **Storefront:** https://fabair-agents.com/store/
- **Documentation:** https://fabair-agents.com/docs/
- **Authoritative Catalog:** https://fabair-agents.com/.well-known/air-store.json
- **OpenAPI 3.1.0 Spec:** https://fabair-agents.com/openapi.json
- **Google A2A AgentCard v0.3:** https://fabair-agents.com/.well-known/agent.json
- **MCP Discovery Manifest:** https://fabair-agents.com/.well-known/mcp.json
- **Agent Guides:** https://fabair-agents.com/llms.txt | https://fabair-agents.com/llms-full.txt
- **Drop-In Agent Skill (`SKILL.md`):** https://fabair-agents.com/tools/faba_skill.md (also included in this repo as `SKILL.md`)
- **Free Offline PQC Auditor CLI:** https://fabair-agents.com/tools/pqc_audit_lite.py

## License

MIT — Copyright (c) 2026 Hopping Distribution, LLC.
