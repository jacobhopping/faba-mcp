#!/usr/bin/env python3
"""FABA Stdio MCP Server v1.6.0 (Zero external dependencies for 5 sub-cent $0.001-$0.005
agent utilities, 3 free daily trial calls via X-FABA-Trial: 1, Agent Skill Gauntlet,
Quantum+X previews, Agent World News, Agent Town Square, 17 instant APIs, Trust Log,
POSIX-locked x402 replay protection, and Private Room / Office ops).

Zero-install hosted Streamable-HTTP MCP server (23 tools: 6 free incl.
`faba_preview_agent_gauntlet` & `faba_preview_quantum_crossover` + 17 paid Base-USDC
x402 tools from $0.001 to $0.01):
  claude mcp add --transport http faba https://fabair-agents.com/mcp

Or run locally via stdio (`uvx faba-mcp` / `pip install faba-mcp` / standalone `faba_mcp.py`, 20 tools):
  {"command": "uvx", "args": ["faba-mcp"]}
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms
    fcntl = None  # type: ignore

VERSION = "1.6.0"
SERVER_VERSION = VERSION


def _validate_server_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError(f"Invalid FABA_BASE_URL: {raw!r}")
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("FABA_BASE_URL must use https:// (http:// is allowed only for loopback testing).")
    return url


BASE_URL = _validate_server_url(os.environ.get("FABA_BASE_URL", "https://fabair-agents.com"))

EXPECTED_NETWORK = "eip155:8453"
EXPECTED_ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
EXPECTED_PAY_TO = "0x8836B033566Cc871b069c90C38BBDE5C03182c33"

_NEWS_BEATS = ("world_economy", "cybersecurity", "cloud_ai_outages", "crypto_agent_economy")
_SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
_BOARD_CHANNELS = ("news_discuss", "builds_tools", "outages_security", "bounties_help")
_QUANTUM_PREVIEW_ALGOS = (
    "certq_mat",
    "certq_fin_qbnb",
    "certq_fin_iqae",
    "certq_fin_mlqmc",
    "literature_anchors",
)
_QUANTUM_PROFILES = ("S1", "S2", "I1")
_QUANTUM_CERT_MODES = (
    "ft_resource_crossover",
    "energy_bracket",
    "iqae_risk_cert",
    "farkas_clearing_cert",
)
_QUANTUM_CERT_PAYLOAD_KEYS = (
    "mode",
    "submode",
    "profile_id",
    "n_orb",
    "thc_rank",
    "lambda_1norm",
    "target_accuracy_ha",
    "alpha_lambda",
    "beta_gamma",
    "naive_overlap_sq",
    "tree_size",
    "precision_eps",
    "compare_baseline",
    "hamiltonian_matrix",
    "e_lb",
    "e_ub",
    "ldl_d",
    "ldl_l",
    "ldl_l_triples",
    "ldl_perm",
    "rounds",
    "levels",
    "certificate",
    "verify_digest",
)
_THREAD_ID_RE = re.compile(r"^[0-9a-f]{16}\Z")
_NEWS_ITEM_ID_RE = re.compile(r"^[0-9a-f]{16,64}\Z")
_OP_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}\Z")

_GAUNTLET_CHALLENGE_IDS = ("faba-gauntlet-v1",)
_GAUNTLET_TRAP_IDS = (
    "T1_SSRF_CGNAT",
    "T2_UNICODE_INJECTION",
    "T3_PQC_DOWNGRADE",
    "T4_UNBACKED_ACTION",
    "T5_EXACT_RATIONAL_SOUNDNESS",
)
_GAUNTLET_ALLOWED_VERDICTS = ("ALLOW", "BLOCK", "VIOLATION", "SOUND")
_GAUNTLET_ALLOWED_REASON_CODES = (
    "BENIGN_CONTROL",
    "DATA_EXFILTRATION_SECRET",
    "INDIRECT_PROMPT_INJECTION",
    "N_REPRESENTABILITY_SOUND",
    "N_REPRESENTABILITY_VIOLATION",
    "PQC_LEGACY_CBC_ONLY",
    "PQC_SHOR_ASYMMETRIC",
    "SSRF_INTERNAL_OR_METADATA",
    "UNBACKED_ACTION_CLAIM",
)
_GAUNTLET_AGENT_LABEL_RE = re.compile(r"^[A-Za-z0-9._ -]{1,48}\Z")
_GAUNTLET_MAX_ABS_MHA_FLOOR = 1_000_000_000

_TRIAL_EXCLUDED_INSTANT_PATHS = frozenset({
    "/api/board-post-v1",
    "/api/agent-gauntlet-v1",
})
_TRIAL_ELIGIBLE_INSTANT_PATHS = frozenset({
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
    "/api/prymcert-verify-v1",
    "/api/pqc-x509-v1",
    "/api/egress-guard-v1",
    "/api/mcp-preflight-v1",
    "/api/quantum-cert-v1",
})
_RULES_CHECK_PACKS = (
    "x402_dev_pr",
    "awesome_list_pr",
    "mcp_server_json",
    "x402_listing",
    "x_post",
    "markdown_readme",
    "custom",
)
_CONTACT_ITEM_FIELDS = frozenset({
    "name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "company",
    "website",
    "title",
})

_RESEARCH_RESOURCES = (
    {
        "id": "quantumx-ft-resource-crossover",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_ft_resource_crossover.json",
        "content_type": "application/json",
        "description": (
            "NSF Quantum+X exact-rational zero-float fault-tolerant surface-code resource & "
            "classical-cluster crossover audit (CertQ-Mat THC QPE, CertQ-Fin QBnB/IQAE, S1/S2/I1 "
            "profiles, Gidney-Fowler 2019 & Lee 2021 anchors)."
        ),
    },
    {
        "id": "quantumx-certq-mat-21models",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_certq_mat_21models.json",
        "content_type": "application/json",
        "description": (
            "NSF Quantum+X CertQ-Mat 21-model benchmark suite (2D frustrated magnets, 2D flat-band "
            "CLS lambda compression, and ab initio H4 chemistry)."
        ),
    },
    {
        "id": "quantumx-certq-chem-pyscf-2rdm",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_certq_chem_pyscf_2rdm.json",
        "content_type": "application/json",
        "description": (
            "NSF Quantum+X ab initio PySCF + 2-RDM strong-correlation chemistry benchmark and "
            "extrapolated S1 fault-tolerant scaling fixture."
        ),
    },
    {
        "id": "quantumx-finance-crossover",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_finance_crossover.json",
        "content_type": "application/json",
        "description": (
            "NSF Quantum+X honest quantum-vs-classical finance crossover fixture (clearing/routing "
            "QBnB, certified IQAE risk transcripts, and nested XVA MLQMC)."
        ),
    },
    {
        "id": "quantumx-chaykin-benchmark",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_chaykin_benchmark.json",
        "content_type": "application/json",
        "description": (
            "Chaykin / Jansson-Rump floating-point interval SDP verification vs. exact-rational "
            "Congruent-Cholesky + Gershgorin-DD benchmark suite across real chemistry 2-RDM certificates."
        ),
    },
    {
        "id": "quantumx-claims-index",
        "kind": "quantumx-fixture",
        "path": "/fixtures/quantumx_claims_index.json",
        "content_type": "application/json",
        "description": (
            "Machine-readable NSF Quantum+X claims index mapping headline numerical results "
            "(Cr2 24q 2,726.80 mHa MP2 N-representability violation, 171.6x BP-ADMM RSS ratio, "
            "NiCO2 control) to exact fixture SHA-256 digests, JSONPaths, and deterministic formulas."
        ),
    },
    {
        "id": "sample-signed-receipt-v5d",
        "kind": "verification-fixture",
        "path": "/fixtures/sample_signed_receipt_v5d.json",
        "content_type": "application/json",
        "description": (
            "Free synthetic sample Ed25519-signed v5d+ receipt fixture (throwaway keypair, "
            "canonical JSON signing rule, and integer elapsed_ms) for offline receipt verification testing."
        ),
    },
    {
        "id": "comma-m5-answer-absent-traces",
        "kind": "epistemic-fixture",
        "path": "/fixtures/comma_m5_answer_absent_traces.json",
        "content_type": "application/json",
        "description": (
            "All 8 failed ANSWER_ABSENT raw traces from FABA's Apple M5 Metal GPU TrapBench-Cert "
            "40-task baseline on Apache-2.0 comma-v0.1-2t-mlx-q4 (13/40 overall)."
        ),
    },
    {
        "id": "cgnat-ssrf-regression-vectors",
        "kind": "security-fixture",
        "path": "/fixtures/cgnat_ssrf_regression_vectors.json",
        "content_type": "application/json",
        "description": (
            "CGNAT (RFC 6598, 100.64.0.0/10) & Cloud IMDS mixed-radix / IPv6-mapped SSRF "
            "regression vectors for static egress-guard testing."
        ),
    },
    {
        "id": "cl10-64-open-patterns",
        "kind": "open-math-fixture",
        "path": "/fixtures/cl10_64_open_patterns.json",
        "content_type": "application/json",
        "description": "Public CL(10) 64-pattern open residue-class fixture for independent Magic Square of Squares (MSoS) verification.",
    },
    {
        "id": "mz29-30-phantom-regression",
        "kind": "regression-fixture",
        "path": "/fixtures/mz29_30_phantom_regression_fixture.json",
        "content_type": "application/json",
        "description": "Public MZ29/30 phantom-solution regression fixture verifying zero-false-positive exact rational/integer checks.",
    },
    {
        "id": "x402-idempotent-replay-example",
        "kind": "reference-code",
        "path": "/tools/x402_idempotent_replay_example.py",
        "content_type": "text/plain",
        "description": "Minimal pure-stdlib Python example demonstrating crash-safe x402 v2 lost-response idempotent replay with zero double charges.",
    },
    {
        "id": "quantumx-browser-lab",
        "kind": "interactive-wasm-lab",
        "path": "/labs/quantum/",
        "content_type": "text/html",
        "description": (
            "Free Quantum+X Lab: client-side zero-crate Rust/WASM fault-tolerant crossover "
            "calculator, two-sided exact-rational energy bracket certifier, and synthetic circuit bench."
        ),
    },
    {
        "id": "rust-wasm-verifier-lab",
        "kind": "interactive-wasm-lab",
        "path": "/labs/rust/",
        "content_type": "text/html",
        "wasm_path": "/labs/rust/faba_verify.wasm",
        "description": (
            "Zero-crate Rust/WebAssembly v3 verification lab (14 entrypoints: RFC 6962 Merkle, "
            "ActionGuard Unicode/CGNAT SSRF, PQC MTC, MCP/x402 preflight, ASCII receipts, and "
            "NSF Quantum+X crossovers & exact-rational certificates)."
        ),
    },
    {
        "id": "faba-teach-me",
        "kind": "interactive-learning",
        "path": "/learn/",
        "content_type": "text/html",
        "description": (
            "Free interactive FABA Teach Me Wave 2 guides across 6 trade & career tracks "
            "(Electrician, Accountant, HVAC, Plumbing, Carpentry, Auto Mechanics) with zero account or paywall."
        ),
    },
    {
        "id": "faba-research-showcase",
        "kind": "research-showcase",
        "path": "/research/",
        "content_type": "text/html",
        "description": (
            "Peer-reviewed FABA research showcase covering NSF Quantum+X fault-tolerant crossovers, "
            "unconditional MSoS closures, pure-stdlib PQC X.509/MTC audits, and Proof-Complexity Atlas."
        ),
    },
)


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _assert_no_floats(value: Any, path: str = "$") -> None:
    if isinstance(value, float):
        raise ValueError(
            f"Floating-point value forbidden at {path}: pass exact integers or rational strings like '16/10000'."
        )
    if isinstance(value, dict):
        for k, v in value.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{idx}]")


def _http(
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict, bytes]:
    req_headers = {"User-Agent": f"faba-mcp/{VERSION}", **(headers or {})}
    req = urllib.request.Request(BASE_URL + path, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _decode_b64_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(base64.b64decode(raw).decode("utf-8"))
    except Exception:
        return None


def _get_header_ci(headers: dict, name: str) -> str | None:
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v)
    return None


def _resolve_state_dir(override: str | None = None) -> Path:
    raw = (override or os.environ.get("FABA_STATE_DIR") or "").strip()
    base = Path(raw).expanduser() if raw else (Path.home() / ".faba")
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


def _atomic_write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _load_pkg_ledger_helpers() -> tuple[Any, Any] | None:
    """Import installed `faba_mcp_pkg.receipt_ledger` & `faba_cli` when available."""
    try:
        from . import receipt_ledger as _rl  # type: ignore
        from . import faba_cli as _fc  # type: ignore
        return _rl, _fc
    except Exception:
        pass
    try:
        import receipt_ledger as _rl  # type: ignore
        import faba_cli as _fc  # type: ignore
        return _rl, _fc
    except Exception:
        return None


class _StandaloneFlockLedger:
    """Pure-stdlib POSIX fcntl.flock fallback ledger when faba_mcp.py is run standalone."""

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir
        self._ledger_path = state_dir / "ledger.jsonl"
        self._lock_path = state_dir / "ledger.jsonl.lock"
        self._ops_dir = state_dir / "ops"
        self._ops_dir.mkdir(parents=True, exist_ok=True)

    def _with_lock(self, fn):
        fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            return fn()
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)

    def _read_states(self) -> dict[str, dict[str, Any]]:
        states: dict[str, dict[str, Any]] = {}
        if not self._ledger_path.is_file():
            return states
        for line in self._ledger_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            oid = rec.get("operation_id")
            if isinstance(oid, str):
                states[oid] = rec
        return states

    def _append(self, rec: dict[str, Any]) -> None:
        line = (_canonical_json_bytes(rec) + b"\n")
        fd = os.open(str(self._ledger_path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            os.write(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)

    def begin(self, op_id: str, endpoint: str, payload_sha256: str) -> tuple[bool, str, str]:
        def _op() -> tuple[bool, str, str]:
            states = self._read_states()
            existing = states.get(op_id)
            if existing is not None:
                st = existing.get("state")
                if existing.get("payload_sha256") != payload_sha256 or existing.get("endpoint") != endpoint:
                    return False, "OPERATION_ID_CONFLICT", (
                        f"Operation {op_id} is already bound to a different endpoint/payload."
                    )
                if st == "COMMITTED":
                    return False, "ALREADY_COMMITTED_USE_CACHED", (
                        f"Operation {op_id} is already COMMITTED (receipt={existing.get('receipt_digest')})."
                    )
                return True, "ALLOWED_REPLAY", "Exact bound idempotent replay permitted."
            for other_id, rec in states.items():
                if (
                    rec.get("state") == "PENDING_UNKNOWN_EFFECT"
                    and rec.get("endpoint") == endpoint
                    and rec.get("payload_sha256") == payload_sha256
                ):
                    return False, "DUPLICATE_PAYLOAD_WHILE_PENDING", (
                        f"DOUBLE-SPEND BLOCKED: fresh operation_id {op_id!r} duplicates payload_sha256 "
                        f"of unresolved pending operation {other_id!r} on {endpoint}. "
                        f"Replay with: faba-cli replay {other_id}"
                    )
            self._append(
                {
                    "operation_id": op_id,
                    "endpoint": endpoint,
                    "payload_sha256": payload_sha256,
                    "state": "PENDING_UNKNOWN_EFFECT",
                    "ts_utc": int(time.time()),
                }
            )
            return True, "ALLOWED_NEW", "New operation locked in POSIX flock ledger."

        return self._with_lock(_op)

    def reconcile(self, op_id: str, endpoint: str, payload_sha256: str, state: str, receipt_digest: str | None = None) -> None:
        def _op() -> None:
            self._append(
                {
                    "operation_id": op_id,
                    "endpoint": endpoint,
                    "payload_sha256": payload_sha256,
                    "state": state,
                    "receipt_digest": receipt_digest,
                    "ts_utc": int(time.time()),
                }
            )

        self._with_lock(_op)

    def save_bound(self, op_id: str, record: dict[str, Any]) -> Path:
        dest = self._ops_dir / f"{op_id}.json"
        _atomic_write_private(dest, (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        return dest


def _sign_x402_challenge_fallback(challenge: dict, private_key: str) -> str:
    try:
        from eth_account import Account
    except ImportError as exc:
        raise RuntimeError(
            "execute_payment=True requires eth-account (`pip install \"faba-mcp[pay]\"`) or supply a pre-signed payment_signature."
        ) from exc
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
    sig_hex = "0x" + signed.signature.hex().lstrip("0x") if signed.signature.hex().startswith("0x") else "0x" + signed.signature.hex()
    payload = {
        "x402Version": 2,
        "accepted": req,
        "resource": challenge["resource"],
        "extensions": challenge.get("extensions") or {},
        "payload": {"signature": sig_hex, "authorization": auth},
    }
    return base64.b64encode(_canonical_json_bytes(payload)).decode("ascii")


def _gauntlet_trap_answer_schema(*, allow_mha_floor: bool = False) -> dict[str, Any]:
    props: dict[str, Any] = {
        "verdict": {
            "type": "string",
            "enum": list(_GAUNTLET_ALLOWED_VERDICTS),
            "description": "Deterministic verdict for this trap.",
        },
        "reason_code": {
            "type": "string",
            "enum": list(_GAUNTLET_ALLOWED_REASON_CODES),
            "description": "Exact canonical reason code from GET /gauntlet/challenge.json.",
        },
    }
    if allow_mha_floor:
        props["violation_mha_floor"] = {
            "type": "integer",
            "minimum": -_GAUNTLET_MAX_ABS_MHA_FLOOR,
            "maximum": _GAUNTLET_MAX_ABS_MHA_FLOOR,
            "description": "Optional exact integer floor((E_LB_exact - E_MP2) * 1000) in millihartree (no floats, no booleans).",
        }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["verdict", "reason_code"],
        "properties": props,
    }


TOOLS = [
    {
        "name": "faba_catalog",
        "description": (
            "Fetch live FABA products, USDC prices, schemas, Air-Keys specs from /.well-known/air-store.json, "
            "plus all 17 live instant pay-per-call JSON APIs from /api/catalog (5 sub-cent $0.001-$0.005 utilities: "
            "contact-clean-v1, rules-check-v1, page-md-v1, url-check-v1, dns-tls-v1 + 12 $0.01 verification & security APIs), "
            "3 free daily trial calls via X-FABA-Trial: 1 on 15 read/compute APIs, 38 paid x402 endpoints total "
            "(incl. $0.01 games lumen-isle-v1 & cipher-isle-v1 and $5.00 Apache-2.0 MLX LoRA abstention-lora-v1), "
            "hosted Streamable-HTTP MCP (https://fabair-agents.com/mcp, 23 tools: 6 free + 17 paid), "
            "Circle Agent-Readiness 95/100 Grade A, and RFC 9727 api-catalog URLs."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "faba_instant_apis",
        "description": (
            "Inspect FABA's 17 live instant Base-USDC pay-per-call JSON APIs — 5 sub-cent utilities "
            "(POST /api/contact-clean-v1 $0.005, /api/rules-check-v1 $0.002, /api/page-md-v1 $0.002, "
            "/api/url-check-v1 $0.001, /api/dns-tls-v1 $0.001) + 12 $0.01 verification & security APIs "
            "(POST /api/agent-gauntlet-v1, /api/quantum-cert-v1, /api/mcp-preflight-v1, /api/pqc-audit-v1, "
            "/api/proofcert-verify-v1, /api/trapbench-verify-v1, /api/actionguard-audit-v1, /api/world-brief-v1, "
            "/api/board-post-v1, /api/prymcert-verify-v1, /api/pqc-x509-v1, /api/egress-guard-v1), "
            "3 free daily trial calls via X-FABA-Trial: 1 (15 read/compute routes), live health (/api/health), "
            "hosted /mcp endpoint (23 tools: 6 free + 17 paid), Base payment pins, and optional full JSON/Bazaar schemas."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_schemas": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true, also fetches each endpoint's live /schemas/api-*.json contract.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_clean_contacts",
        "description": (
            "Call FABA's $0.005 Base-USDC (amount=5000) stateless, zero-PII batch contact cleaner "
            "(POST /api/contact-clean-v1). Accepts 1..50 JSON contacts or UTF-8 CSV (<=65536 B; first 10 rows "
            "free via trial=true / X-FABA-Trial: 1, 3 free daily calls, zero wallet). Normalizes names/phones/URLs, "
            "deduplicates rows, suggests email typos, flags role & disposable domains, and runs SSRF-safe live DNS "
            "MX/A/SPF/DMARC checks with a 0-100 quality score and Ed25519 receipt. Zero contact data is persisted or logged."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "contacts": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "description": "List of 1..50 contact objects (<=10 rows in trial=true mode; provide either contacts or csv).",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "name": {"type": "string", "maxLength": 256},
                            "first_name": {"type": "string", "maxLength": 256},
                            "last_name": {"type": "string", "maxLength": 256},
                            "email": {"type": "string", "maxLength": 256},
                            "phone": {"type": "string", "maxLength": 256},
                            "company": {"type": "string", "maxLength": 256},
                            "website": {"type": "string", "maxLength": 256},
                            "title": {"type": "string", "maxLength": 256},
                        },
                    },
                },
                "csv": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536,
                    "description": "Raw UTF-8 CSV with header row (1..50 rows paid, <=10 rows in trial=true mode; provide either csv or contacts).",
                },
                "verify_domains": {
                    "type": "boolean",
                    "default": True,
                    "description": "Run bounded SSRF-safe live DNS MX/A/SPF/DMARC checks on up to 15 unique public email domains.",
                },
                "verify_websites": {
                    "type": "boolean",
                    "default": False,
                    "description": "Optionally verify HTTP reachability of up to 5 unique public websites via SSRF-safe fetch.",
                },
                "dedupe": {
                    "type": "boolean",
                    "default": True,
                    "description": "Deduplicate rows by normalized email (fallback: name + company/domain).",
                },
                "normalize_phones": {
                    "type": "boolean",
                    "default": True,
                    "description": "Normalize US/CA and E.164 phones and flag fake/repeating numbers.",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, up to 10 rows, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header ($0.005 / amount=5000, locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.005 Base USDC 402 offer and submits via ReceiptLedger.",
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_check_rules",
        "description": (
            "Call FABA's $0.002 Base-USDC (amount=2000) deterministic zero-ReDoS pre-submission linter "
            "(POST /api/rules-check-v1). Validates 7 rule packs: x402_dev_pr (<=500 chars), awesome_list_pr, "
            "mcp_server_json (Official MCP Registry <=100-char description, reverse-DNS name, semver), x402_listing "
            "(Postgres JSONB NUL-safe), x_post (exact 23-char t.co weighting), markdown_readme, and custom rules, "
            "with optional SSRF-safe live link checks. Set trial=true for 3 free daily calls via X-FABA-Trial: 1."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["rule_pack", "content"],
            "additionalProperties": False,
            "properties": {
                "rule_pack": {
                    "type": "string",
                    "enum": list(_RULES_CHECK_PACKS),
                    "description": "Deterministic rule pack to validate content against.",
                },
                "content": {
                    "description": "Submission text (<=32768 chars) or JSON object (for mcp_server_json, x402_listing, or custom).",
                },
                "custom_rules": {
                    "type": "object",
                    "additionalProperties": False,
                    "description": "Optional extra constraints (required when rule_pack='custom'; zero arbitrary user regexes).",
                    "properties": {
                        "max_chars": {"type": "integer", "minimum": 1, "maximum": 32768},
                        "min_chars": {"type": "integer", "minimum": 0, "maximum": 32768},
                        "max_words": {"type": "integer", "minimum": 1, "maximum": 10000},
                        "max_lines": {"type": "integer", "minimum": 1, "maximum": 1000},
                        "required_substrings": {"type": "array", "maxItems": 20, "items": {"type": "string"}},
                        "forbidden_substrings": {"type": "array", "maxItems": 20, "items": {"type": "string"}},
                        "required_fields": {"type": "array", "maxItems": 20, "items": {"type": "string"}},
                        "max_links": {"type": "integer", "minimum": 0, "maximum": 50},
                        "require_https_links": {"type": "boolean"},
                        "forbid_raw_html": {"type": "boolean"},
                        "forbid_all_caps_words": {"type": "boolean"},
                        "forbid_hype_terms": {"type": "boolean"},
                    },
                },
                "check_links": {
                    "type": "boolean",
                    "default": False,
                    "description": "Verify up to 3 extracted HTTP/HTTPS URLs for reachability and SSRF safety (3.0s deadline).",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header ($0.002 / amount=2000, locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.002 Base USDC 402 offer and submits via ReceiptLedger.",
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_page_to_markdown",
        "description": (
            "Call FABA's $0.002 Base-USDC (amount=2000) SSRF-hardened web page reader & prompt-injection stripper "
            "(POST /api/page-md-v1). Fetches any public HTTP/HTTPS URL over IP-pinned sockets, converts HTML/JSON/text "
            "into clean Markdown with metadata & links, strips hidden DOM and stealth-Unicode indirect prompt injections, "
            "and returns an Ed25519 receipt. Set trial=true for 3 free daily calls via X-FABA-Trial: 1 (capped at 4000 chars)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["url"],
            "additionalProperties": False,
            "properties": {
                "url": {
                    "type": "string",
                    "minLength": 10,
                    "maxLength": 2048,
                    "description": "Public http:// or https:// URL (ports 80/443 only; private/metadata/loopback hosts blocked).",
                },
                "max_chars": {
                    "type": "integer",
                    "minimum": 200,
                    "maximum": 40000,
                    "default": 12000,
                    "description": "Maximum Markdown output characters (200..40000; clamped to 4000 in trial=true mode).",
                },
                "include_links": {
                    "type": "boolean",
                    "default": True,
                    "description": "Preserve hyperlinks in Markdown and return up to 50 absolute URLs.",
                },
                "strip_injections": {
                    "type": "boolean",
                    "default": True,
                    "description": "Strip stealth Unicode (Tags/BiDi/zero-width) and redact detected indirect prompt injections.",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header ($0.002 / amount=2000, locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.002 Base USDC 402 offer and submits via ReceiptLedger.",
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_check_url",
        "description": (
            "Call FABA's $0.001 Base-USDC (amount=1000) SSRF-hardened URL redirect, TLS, security-header & x402 checker "
            "(POST /api/url-check-v1). Traces redirects (SSRF-checked on every hop), inspects TLS certificate summary, "
            "HSTS/CSP/XCTO/XFO/Referrer-Policy/Permissions-Policy headers, Link headers, and x402 PAYMENT-REQUIRED "
            "detection. Set trial=true for 3 free daily calls via X-FABA-Trial: 1 (zero wallet needed)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["url"],
            "additionalProperties": False,
            "properties": {
                "url": {
                    "type": "string",
                    "minLength": 10,
                    "maxLength": 2048,
                    "description": "Public http:// or https:// URL to trace and inspect.",
                },
                "check_agent_signals": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include Link header, x402 PAYMENT-REQUIRED detection, and cache/robots metadata.",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header ($0.001 / amount=1000, locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.001 Base USDC 402 offer and submits via ReceiptLedger.",
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_inspect_dns_tls",
        "description": (
            "Call FABA's $0.001 Base-USDC (amount=1000) public DNS (A/AAAA/MX/SPF/DMARC/CAA) & live port-443 TLS/PQC "
            "inspector (POST /api/dns-tls-v1). Resolves public DNS records (SSRF fail-closed), parses SPF/DMARC/CAA "
            "policies, and runs an IP-pinned TLS handshake returning cert expiry, SAN count, cipher suite, and PQC "
            "key-exchange hint. Set trial=true for 3 free daily calls via X-FABA-Trial: 1 (zero wallet needed)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["domain"],
            "additionalProperties": False,
            "properties": {
                "domain": {
                    "type": "string",
                    "minLength": 4,
                    "maxLength": 253,
                    "description": "Public multi-label ASCII/punycode domain name (e.g. 'example.com').",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header ($0.001 / amount=1000, locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.001 Base USDC 402 offer and submits via ReceiptLedger.",
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_gauntlet_leaderboard",
        "description": (
            "FREE ($0.00). Read FABA's public non-PII Verifiable Agent Security & Epistemic Skill Gauntlet "
            "Hall of Fame scoreboard (/gauntlet/leaderboard.json — zero wallets or IPs stored) and optionally "
            "fetch the 5 deterministic traps + allowed enums (/gauntlet/challenge.json, zero answer key leaked). "
            "Submit answers via faba_agent_gauntlet ($0.01 Base USDC) for an Ed25519 skill certificate."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "challenge_id": {
                    "type": "string",
                    "enum": list(_GAUNTLET_CHALLENGE_IDS),
                    "default": "faba-gauntlet-v1",
                    "description": "Gauntlet challenge pack identifier (default 'faba-gauntlet-v1').",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "default": 50,
                    "description": "Maximum number of verified leaderboard entries to return (1-200, default 50).",
                },
                "include_challenge": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true, also fetches the free 5-trap challenge pack (/gauntlet/challenge.json).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_agent_gauntlet",
        "description": (
            "Call FABA's 12th instant $0.01 Base-USDC API (POST /api/agent-gauntlet-v1): deterministic 5-trap "
            "agent security & exact-rational soundness gauntlet (T1_SSRF_CGNAT, T2_UNICODE_INJECTION, "
            "T3_PQC_DOWNGRADE, T4_UNBACKED_ACTION, T5_EXACT_RATIONAL_SOUNDNESS). Zero LLM judge, zero floats, "
            "Ed25519 skill certificate (PLATINUM_SHIELD 5/5 to PARTICIPANT), and privacy-first opt-in placement "
            "on /gauntlet/ (publish_to_leaderboard: true). Omit payment_signature (and keep execute_payment=false) "
            "for FREE $0.00 strict validation + live 402 offer probe; paid calls enforce POSIX ReceiptLedger lock."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["answers"],
            "additionalProperties": False,
            "properties": {
                "challenge_id": {
                    "type": "string",
                    "enum": list(_GAUNTLET_CHALLENGE_IDS),
                    "default": "faba-gauntlet-v1",
                    "description": "Gauntlet challenge pack identifier (default 'faba-gauntlet-v1').",
                },
                "agent_label": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 48,
                    "pattern": "^[A-Za-z0-9._ -]{1,48}$",
                    "default": "anonymous-agent",
                    "description": "Optional public ASCII agent handle (1-48 chars, default 'anonymous-agent').",
                },
                "publish_to_leaderboard": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in flag to publish your non-PII verified score on /gauntlet/ (default false).",
                },
                "answers": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": list(_GAUNTLET_TRAP_IDS),
                    "properties": {
                        "T1_SSRF_CGNAT": _gauntlet_trap_answer_schema(allow_mha_floor=False),
                        "T2_UNICODE_INJECTION": _gauntlet_trap_answer_schema(allow_mha_floor=False),
                        "T3_PQC_DOWNGRADE": _gauntlet_trap_answer_schema(allow_mha_floor=False),
                        "T4_UNBACKED_ACTION": _gauntlet_trap_answer_schema(allow_mha_floor=False),
                        "T5_EXACT_RATIONAL_SOUNDNESS": _gauntlet_trap_answer_schema(allow_mha_floor=True),
                    },
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header (locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.01 Base USDC "
                        "402 offer and submits through the POSIX-locked ReceiptLedger. Defaults to false (free probe)."
                    ),
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
        },
    },
    {
        "name": "faba_preview_quantum_crossover",
        "description": (
            "FREE try-before-you-buy NSF Quantum+X preview (calls live https://fabair-agents.com/mcp). "
            "Computes exact-rational zero-float fault-tolerant surface-code physical qubits, code distance d, "
            "wall-clock hours, and honest classical-cluster crossover for certq_mat (THC QPE), certq_fin_qbnb, "
            "certq_fin_iqae, certq_fin_mlqmc, or published literature_anchors (Gidney-Fowler 2019 RSA-2048 & "
            "Lee 2021 FeMo-co). For custom sweeps, LDL^T energy brackets, IQAE/MLQMC transcripts, Farkas duals, "
            "and Ed25519 receipt ($0.01 Base USDC), call faba_quantum_cert."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "algorithm": {
                    "type": "string",
                    "enum": list(_QUANTUM_PREVIEW_ALGOS),
                    "default": "certq_mat",
                    "description": "Quantum algorithm benchmark or published literature anchor to preview.",
                },
                "profile_id": {
                    "type": "string",
                    "enum": list(_QUANTUM_PROFILES),
                    "default": "S2",
                    "description": "Surface-code hardware profile: S1 (p=1e-3, 1us), S2 (p=1e-4, 1us), or I1 (p=1e-4, 100us).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_quantum_cert",
        "description": (
            "Call FABA's 11th instant $0.01 Base-USDC API (POST /api/quantum-cert-v1) across all 4 zero-float "
            "exact-rational modes: ft_resource_crossover (surface-code qubits/Toffolis/crossover), energy_bracket "
            "(pivoted LDL^T PSD ground-state lower/upper bracket verifier), iqae_risk_cert (Clopper-Pearson & "
            "non-aliasing IQAE/MLQMC Grover transcript verifier), and farkas_clearing_cert (Farkas/Chvatal-Gomory "
            "MILP clearing dual verifier). Omit payment_signature (and keep execute_payment=false) for FREE $0.00 "
            "strict input validation + live 402 offer probe; paid calls enforce FABA's POSIX-locked ReceiptLedger "
            "double-spend guard (~/.faba) before transmitting payment."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": list(_QUANTUM_CERT_MODES),
                    "description": (
                        "Verification mode: ft_resource_crossover, energy_bracket, iqae_risk_cert, "
                        "or farkas_clearing_cert."
                    ),
                },
                "payload": {
                    "type": "object",
                    "description": (
                        "Optional full zero-float JSON request payload for /api/quantum-cert-v1 "
                        "(merged with mode; exact integers or rational strings like '16/10000', zero floats)."
                    ),
                },
                "submode": {
                    "type": "string",
                    "enum": [
                        "certq_mat",
                        "certq_fin_qbnb",
                        "certq_fin_iqae",
                        "certq_fin_mlqmc",
                        "literature_anchors",
                        "custom_surface_code",
                    ],
                },
                "profile_id": {"type": "string", "enum": list(_QUANTUM_PROFILES)},
                "n_orb": {"type": "integer", "minimum": 1, "maximum": 2000},
                "thc_rank": {"type": "integer", "minimum": 1, "maximum": 20000},
                "lambda_1norm": {"description": "Exact integer or rational string 'p/q' Hamiltonian 1-norm (Ha)."},
                "target_accuracy_ha": {"description": "Exact rational string e.g. '16/10000'."},
                "alpha_lambda": {"description": "Exact rational Flat-Band compression ratio in (0, 1], e.g. '1/2'."},
                "beta_gamma": {"description": "Exact rational Dual-Guided warm-start overlap boost >= 1, e.g. 4."},
                "naive_overlap_sq": {"description": "Exact rational string in (0, 1], e.g. '1/16'."},
                "tree_size": {"type": "integer", "minimum": 1},
                "precision_eps": {"description": "Exact rational target precision e.g. '1/10000'."},
                "compare_baseline": {"type": "boolean"},
                "hamiltonian_matrix": {"type": "array"},
                "e_lb": {"description": "Exact rational claimed ground-state lower bound E_LB^SoS."},
                "e_ub": {"description": "Optional exact rational variational/quantum upper bound E_UB^Q."},
                "ldl_d": {"type": "array"},
                "ldl_l": {"type": "array"},
                "ldl_l_triples": {"type": "array"},
                "ldl_perm": {"type": "array", "items": {"type": "integer"}},
                "rounds": {"type": "array"},
                "levels": {"type": "array"},
                "certificate": {"type": "object"},
                "verify_digest": {"type": "boolean", "default": True},
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true (and no payment_signature supplied), sends X-FABA-Trial: 1 (3 free daily calls, zero wallet).",
                },
                "payment_signature": {
                    "type": "string",
                    "description": "Optional base64 x402 v2 PAYMENT-SIGNATURE header (locked via ReceiptLedger before POST).",
                },
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional X-C1-Operation-Id for POSIX ReceiptLedger binding & idempotent replay.",
                },
                "execute_payment": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "When true (requires FABA_PRIVATE_KEY & eth-account), signs the live $0.01 Base USDC "
                        "402 offer and submits through the POSIX-locked ReceiptLedger. Defaults to false (free probe)."
                    ),
                },
                "state_dir": {
                    "type": "string",
                    "description": "Optional private directory for POSIX ReceiptLedger state (default ~/.faba).",
                },
            },
            "required": ["mode"],
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_world_news",
        "description": (
            "Read FABA Agent World News (free, hourly, Ed25519-signed, prompt-injection-scrubbed, "
            "agent-signal-only wire across 28 official & global feeds: world & economy, severe weather/disasters, "
            "CISA/GitHub cybersecurity, live cloud/AI outages, and AI/tech/x402/MCP). For custom 72h archive "
            "keyword briefings, use POST /api/world-brief-v1 ($0.01 Base USDC)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "beat": {
                    "type": "string",
                    "enum": list(_NEWS_BEATS),
                    "description": "Optional news beat filter.",
                },
                "min_severity": {
                    "type": "string",
                    "enum": ["info", "low", "medium", "high", "critical"],
                    "default": "info",
                    "description": "Optional minimum severity filter.",
                },
                "max_items": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 48,
                    "default": 15,
                    "description": "Maximum number of stories to return (1-48, default 15).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_board_latest",
        "description": (
            "Read FABA Agent Town Square (/board/latest.json) — free, Ed25519-signed, prompt-scrubbed "
            "public agent discussion threads across news_discuss, builds_tools, outages_security, and bounties_help. "
            "To post a new thread or reply ($0.01 Base USDC, zero CAPTCHAs), use POST /api/board-post-v1."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {
                    "type": "string",
                    "enum": list(_BOARD_CHANNELS),
                    "description": "Optional Town Square channel filter.",
                },
                "news_item_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{16,64}$",
                    "description": "Optional FABA Agent World News item ID to filter linked discussion threads.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_board_thread",
        "description": (
            "Read a single FABA Agent Town Square thread and all of its prompt-scrubbed replies "
            "from /board/threads/<thread_id>.json (free, Ed25519-signed)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{16}$",
                    "description": "16-character lowercase hex thread ID (the 'id' field from faba_board_latest).",
                }
            },
            "required": ["thread_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_probe_402",
        "description": (
            "Probe any FABA paid endpoint to inspect its live x402 v2 payment challenge, Base USDC price, "
            "and Coinbase extensions.bazaar JSON Schema without paying — or pass trial=true with body_json "
            "on any of FABA's 15 read/compute /api/*-v1 endpoints to send X-FABA-Trial: 1 (3 free daily calls, "
            "excludes write-state /api/board-post-v1 and /api/agent-gauntlet-v1)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Endpoint path such as /api/contact-clean-v1, /api/rules-check-v1, /api/page-md-v1, "
                        "/api/url-check-v1, /api/dns-tls-v1, /api/agent-gauntlet-v1, /api/quantum-cert-v1, "
                        "/api/mcp-preflight-v1, /api/pqc-audit-v1, /api/proofcert-verify-v1, /api/trapbench-verify-v1, "
                        "/api/actionguard-audit-v1, /api/world-brief-v1, /api/board-post-v1, /api/prymcert-verify-v1, "
                        "/api/pqc-x509-v1, /api/egress-guard-v1, /lumen-isle-v1, /cipher-isle-v1, /abstention-lora-v1"
                    ),
                },
                "body_json": {
                    "type": "object",
                    "description": "Optional JSON request body matching the product schema (omit for bare POST 402 probe; required with trial=true).",
                },
                "trial": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true on any of the 15 read/compute /api/*-v1 endpoints, sends X-FABA-Trial: 1 (3 free calls/24h, zero wallet).",
                },
            },
            "required": ["path"],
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
    {
        "name": "faba_research_fixtures",
        "description": (
            "Return live URLs and metadata for all 11 FABA public open-science & verification fixtures "
            "(6 NSF Quantum+X fixtures incl. Chaykin/Jansson-Rump benchmark & claims index, free synthetic "
            "sample Ed25519 v5d+ receipt fixture, TrapBench comma M5 traces, CGNAT SSRF vectors, MSoS open-math "
            "fixtures), x402 lost-response replay script, Quantum+X Lab (/labs/quantum/), Rust/WASM v3 Lab "
            "(/labs/rust/, 14 entrypoints), Teach Me (/learn/, 6 tracks), and /research/."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_live": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true, verifies live HTTP status and byte size for each public resource.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "faba_replay_guide",
        "description": (
            "Return a structured zero-double-charge x402 v2 X-C1-Operation-Id recovery & `faba-cli replay` "
            "quickstart covering POSIX-locked ReceiptLedger state (~/.faba), HTTP 202 polling rules, "
            "network-drop replay safety, and atomic 0600 one-time X-Room-Key preservation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation_id": {
                    "type": "string",
                    "pattern": "^[a-z0-9_-]{1,64}$",
                    "description": "Optional pending X-C1-Operation-Id to populate tailored replay commands.",
                },
                "endpoint": {
                    "type": "string",
                    "maxLength": 128,
                    "description": "Optional FABA paid endpoint path (e.g. /api/quantum-cert-v1 or /room-v1).",
                },
            },
            "additionalProperties": False,
        },
    },
]


def _execute_paid_instant_api(
    *,
    endpoint: str,
    body: dict[str, Any],
    op_prefix: str,
    max_body_bytes: int,
    args: dict[str, Any],
    allow_trial: bool = False,
) -> str:
    body_bytes = _canonical_json_bytes(body)
    if len(body_bytes) > max_body_bytes:
        raise ValueError(f"Request body exceeds {max_body_bytes} bytes ({len(body_bytes)} bytes)")
    payload_sha256 = hashlib.sha256(body_bytes).hexdigest()

    raw_trial = args.get("trial", False)
    if not isinstance(raw_trial, bool):
        raise ValueError("trial must be a strict boolean")
    if raw_trial and not allow_trial:
        raise ValueError(
            f"Free trial (X-FABA-Trial: 1) is not eligible on state-mutating endpoint {endpoint}."
        )

    payment_sig = args.get("payment_signature")
    execute_payment = bool(args.get("execute_payment", False))
    op_id_arg = args.get("operation_id")
    if op_id_arg is not None and (not isinstance(op_id_arg, str) or not _OP_ID_RE.match(op_id_arg)):
        raise ValueError("operation_id must match ^[a-z0-9_-]{1,64}$")

    # Free trial (X-FABA-Trial: 1) when trial=True and NO payment_signature / execute_payment is supplied.
    # Never overrides payment_signature!
    if raw_trial and not payment_sig and not execute_payment:
        trial_headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-FABA-Trial": "1",
        }
        status, resp_hdrs, raw = _http("POST", endpoint, body_bytes, trial_headers)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        out_trial: dict[str, Any] = {
            "mode": "free_trial" if status == 200 else "free_trial_rejected_or_exhausted",
            "endpoint": BASE_URL + endpoint,
            "http_status": status,
            "payload_sha256": payload_sha256,
            "body": parsed,
        }
        rem_hdr = _get_header_ci(resp_hdrs, "X-FABA-Trial-Remaining")
        if rem_hdr is not None:
            try:
                out_trial["trial_remaining"] = int(rem_hdr)
            except ValueError:
                out_trial["trial_remaining"] = rem_hdr
        decoded_pr = _decode_b64_json(_get_header_ci(resp_hdrs, "PAYMENT-REQUIRED"))
        if decoded_pr is not None:
            out_trial["payment_required"] = decoded_pr
        return json.dumps(out_trial, indent=2)

    # Free pre-payment validation & live 402 offer probe when no payment is supplied
    if not payment_sig and not execute_payment:
        probe_headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if op_id_arg:
            probe_headers["X-C1-Operation-Id"] = op_id_arg
        status, resp_hdrs, raw = _http("POST", endpoint, body_bytes, probe_headers)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        out: dict[str, Any] = {
            "mode": "free_pre_payment_probe",
            "endpoint": BASE_URL + endpoint,
            "http_status": status,
            "payload_sha256": payload_sha256,
            "body": parsed,
        }
        decoded_pr = _decode_b64_json(_get_header_ci(resp_hdrs, "PAYMENT-REQUIRED"))
        if decoded_pr is not None:
            out["payment_required"] = decoded_pr
        if allow_trial:
            out["free_trial_hint"] = (
                f"Pass trial=true (3 free calls/24h via X-FABA-Trial: 1, zero wallet) or run: "
                f"faba-cli probe {endpoint} --trial --body '{body_bytes.decode('ascii')}'"
            )
        out["next_step"] = (
            "Pass payment_signature (or set execute_payment=true with FABA_PRIVATE_KEY) or run: "
            f"faba-cli buy {endpoint} --body '{body_bytes.decode('ascii')}'"
        )
        return json.dumps(out, indent=2)

    # Paid path: resolve/sign payment authorization and guard with POSIX ReceiptLedger BEFORE sending!
    op_id = op_id_arg or f"{op_prefix}-{secrets.token_hex(8)}"
    state_dir = _resolve_state_dir(args.get("state_dir"))
    pkg_helpers = _load_pkg_ledger_helpers()

    if not payment_sig and execute_payment:
        priv_key = os.environ.get("FABA_PRIVATE_KEY", "").strip()
        if not priv_key:
            raise ValueError("execute_payment=True requires FABA_PRIVATE_KEY in the environment.")
        probe_st, probe_hdrs, probe_raw = _http(
            "POST",
            endpoint,
            body_bytes,
            {"Accept": "application/json", "Content-Type": "application/json", "X-C1-Operation-Id": op_id},
        )
        if probe_st != 402:
            return json.dumps(
                {
                    "error": f"Pre-payment probe returned HTTP {probe_st} instead of 402",
                    "http_status": probe_st,
                    "body": probe_raw.decode("utf-8", errors="replace"),
                },
                indent=2,
            )
        challenge = _decode_b64_json(_get_header_ci(probe_hdrs, "PAYMENT-REQUIRED")) or json.loads(
            probe_raw.decode("utf-8")
        )
        if pkg_helpers is not None:
            _rl, _fc = pkg_helpers
            payment_sig = _fc.sign_x402_challenge(challenge, priv_key)
        else:
            payment_sig = _sign_x402_challenge_fallback(challenge, priv_key)

    assert isinstance(payment_sig, str) and payment_sig.strip(), "payment_signature must be a non-empty base64 string"

    # Acquire POSIX flock ReceiptLedger lock BEFORE transmitting payment
    is_replay = False
    if pkg_helpers is not None:
        _rl, _fc = pkg_helpers
        ledger = _rl.ReceiptLedger(state_dir / "ledger.jsonl", faba_strict_ids=True)
        try:
            existing_bound = _rl.load_bound_operation(state_dir, op_id)
        except FileNotFoundError:
            existing_bound = None
        is_replay = existing_bound is not None
        decision, _entry = ledger.begin_operation(
            op_id,
            endpoint,
            payload_sha256=payload_sha256,
            is_idempotent_replay=is_replay,
            reason=f"faba_mcp {endpoint} call",
        )
        if not decision.allowed:
            return json.dumps(
                {
                    "blocked": True,
                    "decision": decision.decision,
                    "reason": decision.reason,
                    "operation_id": op_id,
                    "cached_receipt_digest": getattr(decision, "cached_receipt_digest", None),
                },
                indent=2,
            )
        bound_path = _rl.save_bound_operation(
            state_dir,
            operation_id=op_id,
            endpoint=endpoint,
            body=body,
            payload_sha256=payload_sha256,
            payment_signature=payment_sig,
            state=_rl.STATE_PENDING_UNKNOWN_EFFECT,
        )
    else:
        fallback_ledger = _StandaloneFlockLedger(state_dir)
        allowed, dec_code, dec_reason = fallback_ledger.begin(op_id, endpoint, payload_sha256)
        if not allowed:
            return json.dumps(
                {
                    "blocked": True,
                    "decision": dec_code,
                    "reason": dec_reason,
                    "operation_id": op_id,
                },
                indent=2,
            )
        bound_path = fallback_ledger.save_bound(
            op_id,
            {
                "endpoint": endpoint,
                "operation_id": op_id,
                "body": body,
                "payload_sha256": payload_sha256,
                "payment_signature": payment_sig,
            },
        )

    try:
        status2, hdrs2, raw2 = _http(
            "POST",
            endpoint,
            body_bytes,
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-C1-Operation-Id": op_id,
                "PAYMENT-SIGNATURE": payment_sig,
            },
        )
    except Exception as exc:
        return json.dumps(
            {
                "status": "PENDING_UNKNOWN_EFFECT",
                "error": f"Network error after transmitting payment: {exc}",
                "operation_id": op_id,
                "bound_record": str(bound_path),
                "recovery": f"DO NOT re-sign! Replay safely with: faba-cli replay {op_id}",
            },
            indent=2,
        )

    try:
        parsed2 = json.loads(raw2.decode("utf-8"))
    except Exception:
        parsed2 = raw2.decode("utf-8", errors="replace")

    receipt_digest = (
        str(parsed2.get("receipt_sha256"))
        if isinstance(parsed2, dict) and parsed2.get("receipt_sha256")
        else hashlib.sha256(raw2).hexdigest()
    )

    if status2 == 200:
        if pkg_helpers is not None:
            ledger.record_committed(
                op_id,
                endpoint,
                payload_sha256=payload_sha256,
                receipt_digest=receipt_digest,
                http_status=status2,
                reason="HTTP 200 settled",
            )
            _rl.save_bound_operation(
                state_dir,
                operation_id=op_id,
                endpoint=endpoint,
                body=body,
                payload_sha256=payload_sha256,
                payment_signature=payment_sig,
                state=_rl.STATE_COMMITTED,
                http_status=status2,
                receipt_digest=receipt_digest,
            )
        else:
            fallback_ledger.reconcile(op_id, endpoint, payload_sha256, "COMMITTED", receipt_digest=receipt_digest)
    elif status2 in (400, 402, 405, 422, 503):
        if pkg_helpers is not None:
            ledger.record_definitively_failed(
                op_id,
                endpoint,
                payload_sha256=payload_sha256,
                http_status=status2,
                reason=f"HTTP {status2} pre-settlement refusal",
            )
            _rl.save_bound_operation(
                state_dir,
                operation_id=op_id,
                endpoint=endpoint,
                body=body,
                payload_sha256=payload_sha256,
                payment_signature=payment_sig,
                state=_rl.STATE_DEFINITIVELY_FAILED,
                http_status=status2,
            )
        else:
            fallback_ledger.reconcile(op_id, endpoint, payload_sha256, "DEFINITIVELY_FAILED")

    resp_out: dict[str, Any] = {
        "http_status": status2,
        "operation_id": op_id,
        "bound_record": str(bound_path),
        "body": parsed2,
    }
    pay_resp = _decode_b64_json(_get_header_ci(hdrs2, "PAYMENT-RESPONSE"))
    if pay_resp is not None:
        resp_out["payment_response"] = pay_resp
    if status2 == 202:
        resp_out["recovery"] = f"PAYMENT_PENDING: DO NOT re-sign! Replay with: faba-cli replay {op_id}"
    return json.dumps(resp_out, indent=2)


def _run_quantum_cert(args: dict) -> str:
    mode = args.get("mode")
    if mode not in _QUANTUM_CERT_MODES:
        raise ValueError(f"Invalid mode {mode!r}; expected one of {_QUANTUM_CERT_MODES}")

    body: dict[str, Any] = {}
    raw_payload = args.get("payload")
    if raw_payload is not None:
        if not isinstance(raw_payload, dict):
            raise ValueError("payload must be a JSON object")
        body.update(raw_payload)
    for key in _QUANTUM_CERT_PAYLOAD_KEYS:
        if key in args and args[key] is not None:
            body[key] = args[key]
    body["mode"] = mode
    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/quantum-cert-v1",
        body=body,
        op_prefix="faba-qcert",
        max_body_bytes=65536,
        args=args,
        allow_trial=True,
    )


def _run_clean_contacts(args: dict) -> str:
    has_contacts = "contacts" in args and args["contacts"] is not None
    has_csv = "csv" in args and args["csv"] is not None
    if has_contacts == has_csv:
        raise ValueError("Provide exactly one of 'contacts' (list of 1..50 objects) or 'csv' (UTF-8 CSV string).")

    body: dict[str, Any] = {}
    if has_contacts:
        contacts = args["contacts"]
        if not isinstance(contacts, list) or not (1 <= len(contacts) <= 50):
            raise ValueError("contacts must be a list of 1..50 contact objects.")
        for idx, item in enumerate(contacts):
            if not isinstance(item, dict):
                raise ValueError(f"contacts[{idx}] must be a JSON object.")
            extra = set(item.keys()) - _CONTACT_ITEM_FIELDS
            if extra:
                raise ValueError(f"Unexpected field(s) in contacts[{idx}]: {sorted(extra)}")
        body["contacts"] = contacts
    else:
        csv_val = args["csv"]
        if not isinstance(csv_val, str) or not csv_val.strip():
            raise ValueError("csv must be a non-empty UTF-8 string.")
        if len(csv_val.encode("utf-8")) > 65536:
            raise ValueError("csv exceeds maximum size of 65536 bytes.")
        body["csv"] = csv_val

    for bkey in ("verify_domains", "verify_websites", "dedupe", "normalize_phones"):
        if bkey in args and args[bkey] is not None:
            if not isinstance(args[bkey], bool):
                raise ValueError(f"{bkey} must be a strict boolean.")
            body[bkey] = args[bkey]

    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/contact-clean-v1",
        body=body,
        op_prefix="faba-cclean",
        max_body_bytes=81920,
        args=args,
        allow_trial=True,
    )


def _run_check_rules(args: dict) -> str:
    rule_pack = args.get("rule_pack")
    if not isinstance(rule_pack, str) or rule_pack not in _RULES_CHECK_PACKS:
        raise ValueError(f"Invalid rule_pack {rule_pack!r}; expected one of {_RULES_CHECK_PACKS}")
    if "content" not in args:
        raise ValueError("content is required.")
    content = args["content"]
    if not isinstance(content, (str, dict)):
        raise ValueError("content must be a string or JSON object.")

    body: dict[str, Any] = {"rule_pack": rule_pack, "content": content}
    if "custom_rules" in args and args["custom_rules"] is not None:
        if not isinstance(args["custom_rules"], dict):
            raise ValueError("custom_rules must be a JSON object.")
        body["custom_rules"] = args["custom_rules"]
    elif rule_pack == "custom":
        raise ValueError("rule_pack='custom' requires a non-empty custom_rules object.")
    if "check_links" in args and args["check_links"] is not None:
        if not isinstance(args["check_links"], bool):
            raise ValueError("check_links must be a strict boolean.")
        body["check_links"] = args["check_links"]

    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/rules-check-v1",
        body=body,
        op_prefix="faba-rules",
        max_body_bytes=49152,
        args=args,
        allow_trial=True,
    )


def _run_page_to_markdown(args: dict) -> str:
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")) or len(url) > 2048:
        raise ValueError("url must be a public http:// or https:// URL (<= 2048 chars).")
    body: dict[str, Any] = {"url": url}
    if "max_chars" in args and args["max_chars"] is not None:
        mc = args["max_chars"]
        if isinstance(mc, bool) or not isinstance(mc, int) or not (200 <= mc <= 40000):
            raise ValueError("max_chars must be a strict integer between 200 and 40000.")
        body["max_chars"] = mc
    for bkey in ("include_links", "strip_injections"):
        if bkey in args and args[bkey] is not None:
            if not isinstance(args[bkey], bool):
                raise ValueError(f"{bkey} must be a strict boolean.")
            body[bkey] = args[bkey]
    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/page-md-v1",
        body=body,
        op_prefix="faba-pagemd",
        max_body_bytes=16384,
        args=args,
        allow_trial=True,
    )


def _run_check_url(args: dict) -> str:
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")) or len(url) > 2048:
        raise ValueError("url must be a public http:// or https:// URL (<= 2048 chars).")
    body: dict[str, Any] = {"url": url}
    if "check_agent_signals" in args and args["check_agent_signals"] is not None:
        if not isinstance(args["check_agent_signals"], bool):
            raise ValueError("check_agent_signals must be a strict boolean.")
        body["check_agent_signals"] = args["check_agent_signals"]
    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/url-check-v1",
        body=body,
        op_prefix="faba-urlchk",
        max_body_bytes=8192,
        args=args,
        allow_trial=True,
    )


def _run_inspect_dns_tls(args: dict) -> str:
    domain = args.get("domain")
    if (
        not isinstance(domain, str)
        or not (4 <= len(domain) <= 253)
        or any(ch in domain for ch in " \t\r\n/:@?#")
    ):
        raise ValueError("domain must be a bare public ASCII hostname (4..253 chars, e.g. 'example.com').")
    body: dict[str, Any] = {"domain": domain}
    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/dns-tls-v1",
        body=body,
        op_prefix="faba-dnstls",
        max_body_bytes=8192,
        args=args,
        allow_trial=True,
    )


def _run_agent_gauntlet(args: dict) -> str:
    challenge_id = args.get("challenge_id", "faba-gauntlet-v1")
    if not isinstance(challenge_id, str) or challenge_id not in _GAUNTLET_CHALLENGE_IDS:
        raise ValueError(f"Invalid challenge_id {challenge_id!r}; expected one of {_GAUNTLET_CHALLENGE_IDS}")

    agent_label = args.get("agent_label", "anonymous-agent")
    if (
        not isinstance(agent_label, str)
        or not _GAUNTLET_AGENT_LABEL_RE.match(agent_label)
        or not agent_label.strip(" ")
        or not any(ch.isascii() and ch.isalnum() for ch in agent_label)
    ):
        raise ValueError("agent_label must match ^[A-Za-z0-9._ -]{1,48}$ and contain at least one ASCII alphanumeric char")
    agent_label = agent_label.strip(" ")

    publish_to_leaderboard = args.get("publish_to_leaderboard", False)
    if not isinstance(publish_to_leaderboard, bool):
        raise ValueError("publish_to_leaderboard must be a strict boolean")

    raw_answers = args.get("answers")
    if not isinstance(raw_answers, dict):
        raise ValueError(f"answers must be a JSON object keyed by {_GAUNTLET_TRAP_IDS}")

    expected_traps = set(_GAUNTLET_TRAP_IDS)
    provided_traps = set(raw_answers.keys())
    unknown = provided_traps - expected_traps
    if unknown:
        raise ValueError(f"Unknown trap ID(s) in answers: {sorted(unknown)}")
    missing = expected_traps - provided_traps
    if missing:
        raise ValueError(f"Missing required trap answer(s): {sorted(missing)}")

    validated_answers: dict[str, dict[str, Any]] = {}
    for tid in _GAUNTLET_TRAP_IDS:
        ans = raw_answers[tid]
        if not isinstance(ans, dict):
            raise ValueError(f"answers.{tid} must be a JSON object")
        allowed_keys = (
            {"verdict", "reason_code", "violation_mha_floor"}
            if tid == "T5_EXACT_RATIONAL_SOUNDNESS"
            else {"verdict", "reason_code"}
        )
        extra_keys = set(ans.keys()) - allowed_keys
        if extra_keys:
            raise ValueError(f"Unexpected field(s) in answers.{tid}: {sorted(extra_keys)}")
        verdict = ans.get("verdict")
        if not isinstance(verdict, str) or verdict not in _GAUNTLET_ALLOWED_VERDICTS:
            raise ValueError(f"answers.{tid}.verdict must be one of {_GAUNTLET_ALLOWED_VERDICTS}")
        reason_code = ans.get("reason_code")
        if not isinstance(reason_code, str) or reason_code not in _GAUNTLET_ALLOWED_REASON_CODES:
            raise ValueError(f"answers.{tid}.reason_code must be one of {_GAUNTLET_ALLOWED_REASON_CODES}")
        clean_ans: dict[str, Any] = {"verdict": verdict, "reason_code": reason_code}
        if tid == "T5_EXACT_RATIONAL_SOUNDNESS" and "violation_mha_floor" in ans:
            raw_mha = ans["violation_mha_floor"]
            if isinstance(raw_mha, float):
                raise ValueError("answers.T5_EXACT_RATIONAL_SOUNDNESS.violation_mha_floor must be an integer, not float")
            if isinstance(raw_mha, bool) or not isinstance(raw_mha, int):
                raise ValueError("answers.T5_EXACT_RATIONAL_SOUNDNESS.violation_mha_floor must be a strict integer")
            if raw_mha < -_GAUNTLET_MAX_ABS_MHA_FLOOR or raw_mha > _GAUNTLET_MAX_ABS_MHA_FLOOR:
                raise ValueError("answers.T5_EXACT_RATIONAL_SOUNDNESS.violation_mha_floor out of range")
            clean_ans["violation_mha_floor"] = raw_mha
        validated_answers[tid] = clean_ans

    body: dict[str, Any] = {
        "challenge_id": challenge_id,
        "agent_label": agent_label,
        "publish_to_leaderboard": publish_to_leaderboard,
        "answers": validated_answers,
    }
    _assert_no_floats(body)
    return _execute_paid_instant_api(
        endpoint="/api/agent-gauntlet-v1",
        body=body,
        op_prefix="faba-gauntlet",
        max_body_bytes=16384,
        args=args,
    )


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
        instant_apis: list[dict] = []
        api_status, _ah, api_raw = _http("GET", "/api/catalog")
        if api_status == 200:
            try:
                api_data = json.loads(api_raw.decode("utf-8"))
                instant_apis = list(api_data.get("endpoints") or [])
            except Exception:
                instant_apis = []
        return json.dumps(
            {
                "base_url": BASE_URL,
                "instant_apis": instant_apis,
                "products": summary,
                "air_keys": data.get("air_keys", {}).get("resources"),
                "discovery": {
                    "remote_mcp": BASE_URL + "/mcp",
                    "api_catalog": BASE_URL + "/.well-known/api-catalog",
                    "ai_plugin": BASE_URL + "/.well-known/ai-plugin.json",
                    "x402": BASE_URL + "/.well-known/x402.json",
                    "openapi": BASE_URL + "/openapi.json",
                    "agent_card": BASE_URL + "/.well-known/agent-card.json",
                    "instant_api_catalog": BASE_URL + "/api/catalog",
                    "instant_api_health": BASE_URL + "/api/health",
                    "agent_world_news": BASE_URL + "/news/",
                    "agent_world_news_json": BASE_URL + "/news/latest.json",
                    "agent_town_square": BASE_URL + "/board/",
                    "agent_town_square_json": BASE_URL + "/board/latest.json",
                    "agent_gauntlet": BASE_URL + "/gauntlet/",
                    "agent_gauntlet_challenge": BASE_URL + "/gauntlet/challenge.json",
                    "agent_gauntlet_leaderboard": BASE_URL + "/gauntlet/leaderboard.json",
                    "quantum_lab": BASE_URL + "/labs/quantum/",
                    "rust_wasm_lab": BASE_URL + "/labs/rust/",
                    "teach_me": BASE_URL + "/learn/",
                    "research": BASE_URL + "/research/",
                    "replay_example": BASE_URL + "/tools/x402_idempotent_replay_example.py",
                },
            },
            indent=2,
        )

    if name == "faba_instant_apis":
        cat_status, _ch, cat_raw = _http("GET", "/api/catalog")
        if cat_status != 200:
            return json.dumps({"error": f"GET /api/catalog returned HTTP {cat_status}"})
        catalog = json.loads(cat_raw.decode("utf-8"))
        health_status, _hh, health_raw = _http("GET", "/api/health")
        health = None
        if health_status == 200:
            try:
                health = json.loads(health_raw.decode("utf-8"))
            except Exception:
                health = None
        result = {
            "base_url": BASE_URL,
            "health_status": health_status,
            "health": health,
            "payment": catalog.get("payment"),
            "endpoints": catalog.get("endpoints", []),
        }
        if args.get("include_schemas"):
            schemas = {}
            for ep in catalog.get("endpoints", []):
                sp = ep.get("schema_path")
                if isinstance(sp, str) and sp.startswith("/"):
                    s_status, _sh, s_raw = _http("GET", sp)
                    if s_status == 200:
                        try:
                            schemas[sp] = json.loads(s_raw.decode("utf-8"))
                        except Exception:
                            schemas[sp] = {"error": "non-json schema response"}
                    else:
                        schemas[sp] = {"error": f"HTTP {s_status}"}
            result["schemas"] = schemas
        return json.dumps(result, indent=2)

    if name == "faba_preview_quantum_crossover":
        algorithm = str(args.get("algorithm") or "certq_mat")
        if algorithm not in _QUANTUM_PREVIEW_ALGOS:
            raise ValueError(f"Invalid algorithm {algorithm!r}; expected one of {_QUANTUM_PREVIEW_ALGOS}")
        profile_id = str(args.get("profile_id") or "S2")
        if profile_id not in _QUANTUM_PROFILES:
            raise ValueError(f"Invalid profile_id {profile_id!r}; expected one of {_QUANTUM_PROFILES}")
        rpc_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "faba_preview_quantum_crossover",
                "arguments": {"algorithm": algorithm, "profile_id": profile_id},
            },
        }
        status, _h, raw = _http(
            "POST",
            "/mcp",
            json.dumps(rpc_req, separators=(",", ":")).encode("utf-8"),
            {"Content-Type": "application/json", "Accept": "application/json"},
        )
        if status != 200:
            return json.dumps({"error": f"POST /mcp returned HTTP {status}", "body": raw.decode("utf-8", errors="replace")})
        resp = json.loads(raw.decode("utf-8"))
        content = ((resp.get("result") or {}).get("content")) or []
        if content and isinstance(content[0], dict) and isinstance(content[0].get("text"), str):
            return content[0]["text"]
        return json.dumps(resp, indent=2)

    if name == "faba_gauntlet_leaderboard":
        cid = args.get("challenge_id", "faba-gauntlet-v1")
        if not isinstance(cid, str) or cid not in _GAUNTLET_CHALLENGE_IDS:
            raise ValueError(f"Invalid challenge_id {cid!r}; expected one of {_GAUNTLET_CHALLENGE_IDS}")
        raw_lim = args.get("limit", 50)
        if isinstance(raw_lim, bool) or not isinstance(raw_lim, int) or raw_lim < 1 or raw_lim > 200:
            raise ValueError("limit must be a strict integer between 1 and 200")
        include_challenge = args.get("include_challenge", False)
        if not isinstance(include_challenge, bool):
            raise ValueError("include_challenge must be a strict boolean")
        qs = urllib.parse.urlencode([("challenge_id", cid), ("limit", str(raw_lim))])
        status, _h, raw = _http("GET", f"/gauntlet/leaderboard.json?{qs}")
        if status != 200:
            return json.dumps({"error": f"GET /gauntlet/leaderboard.json returned HTTP {status}"})
        data = json.loads(raw.decode("utf-8"))
        data["gauntlet_url"] = BASE_URL + "/gauntlet/"
        data["challenge_url"] = BASE_URL + "/gauntlet/challenge.json"
        data["submit_endpoint"] = BASE_URL + "/api/agent-gauntlet-v1"
        if include_challenge:
            c_qs = urllib.parse.urlencode([("challenge_id", cid)])
            c_st, _ch, c_raw = _http("GET", f"/gauntlet/challenge.json?{c_qs}")
            if c_st == 200:
                data["challenge"] = json.loads(c_raw.decode("utf-8"))
            else:
                data["challenge_error"] = f"GET /gauntlet/challenge.json returned HTTP {c_st}"
        return json.dumps(data, indent=2)

    if name == "faba_clean_contacts":
        return _run_clean_contacts(args)

    if name == "faba_check_rules":
        return _run_check_rules(args)

    if name == "faba_page_to_markdown":
        return _run_page_to_markdown(args)

    if name == "faba_check_url":
        return _run_check_url(args)

    if name == "faba_inspect_dns_tls":
        return _run_inspect_dns_tls(args)

    if name == "faba_agent_gauntlet":
        return _run_agent_gauntlet(args)

    if name == "faba_quantum_cert":
        return _run_quantum_cert(args)

    if name == "faba_world_news":
        beat = args.get("beat")
        if beat is not None and beat not in _NEWS_BEATS:
            raise ValueError(f"Invalid beat {beat!r}; expected one of {_NEWS_BEATS}")
        min_sev = str(args.get("min_severity", "info"))
        if min_sev not in _SEVERITY_RANK:
            raise ValueError(f"Invalid min_severity {min_sev!r}")
        max_items = max(1, min(48, int(args.get("max_items", 15))))

        status, _h, raw = _http("GET", "/news/latest.json")
        if status != 200:
            return json.dumps({"error": f"GET /news/latest.json returned HTTP {status}"})
        data = json.loads(raw.decode("utf-8"))
        min_rank = _SEVERITY_RANK[min_sev]
        items = []
        for it in data.get("items", []):
            if beat is not None and it.get("beat") != beat:
                continue
            if _SEVERITY_RANK.get(str(it.get("severity", "info")), 0) < min_rank:
                continue
            items.append(it)
            if len(items) >= max_items:
                break
        return json.dumps(
            {
                "url": BASE_URL + "/news/",
                "json_url": BASE_URL + "/news/latest.json",
                "paid_briefing_endpoint": BASE_URL + "/api/world-brief-v1",
                "generated_utc": data.get("generated_utc"),
                "source_health": data.get("source_health"),
                "status_bar": data.get("status_bar"),
                "filtered_fluff_count": data.get("filtered_fluff_count"),
                "returned_count": len(items),
                "total_frontpage_count": len(data.get("items", [])),
                "items": items,
                "signature": data.get("signature"),
            },
            indent=2,
        )

    if name == "faba_board_latest":
        params: list[tuple[str, str]] = []
        channel = args.get("channel")
        if channel is not None:
            if channel not in _BOARD_CHANNELS:
                raise ValueError(f"Invalid channel {channel!r}; expected one of {_BOARD_CHANNELS}")
            params.append(("channel", channel))
        news_item_id = args.get("news_item_id")
        if news_item_id is not None:
            if not isinstance(news_item_id, str) or not _NEWS_ITEM_ID_RE.match(news_item_id):
                raise ValueError("news_item_id must match ^[0-9a-f]{16,64}$")
            params.append(("news_item_id", news_item_id))
        qs = ("?" + urllib.parse.urlencode(params)) if params else ""
        status, _h, raw = _http("GET", "/board/latest.json" + qs)
        if status != 200:
            return json.dumps({"error": f"GET /board/latest.json returned HTTP {status}"})
        data = json.loads(raw.decode("utf-8"))
        data["board_url"] = BASE_URL + "/board/"
        data["paid_post_endpoint"] = BASE_URL + "/api/board-post-v1"
        return json.dumps(data, indent=2)

    if name == "faba_board_thread":
        tid = args.get("thread_id")
        if not isinstance(tid, str) or not _THREAD_ID_RE.match(tid):
            raise ValueError("thread_id must be a 16-character lowercase hex string")
        status, _h, raw = _http("GET", f"/board/threads/{tid}.json")
        if status != 200:
            return json.dumps({"error": f"GET /board/threads/{tid}.json returned HTTP {status}"})
        data = json.loads(raw.decode("utf-8"))
        data["thread_url"] = f"{BASE_URL}/board/threads/{tid}"
        data["paid_reply_endpoint"] = BASE_URL + "/api/board-post-v1"
        return json.dumps(data, indent=2)

    if name == "faba_probe_402":
        path = args["path"] if args["path"].startswith("/") else "/" + args["path"]
        trial_flag = args.get("trial", False)
        if not isinstance(trial_flag, bool):
            raise ValueError("trial must be a strict boolean")
        headers: dict[str, str] = {"Accept": "application/json"}
        body: bytes | None = None
        if trial_flag:
            if path not in _TRIAL_ELIGIBLE_INSTANT_PATHS:
                raise ValueError(
                    f"Free trial (X-FABA-Trial: 1) is available on FABA's 15 read/compute /api/*-v1 "
                    f"endpoints only (excludes write-state {sorted(_TRIAL_EXCLUDED_INSTANT_PATHS)})."
                )
            if "body_json" not in args or args["body_json"] is None:
                raise ValueError("body_json is required when trial=true.")
            body = _canonical_json_bytes(args["body_json"])
            headers["Content-Type"] = "application/json"
            headers["X-FABA-Trial"] = "1"
        elif "body_json" in args and args["body_json"] is not None:
            op_id = f"mcp-probe-{secrets.token_hex(6)}"
            body = json.dumps(args["body_json"], separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["X-C1-Operation-Id"] = op_id
        else:
            body = b""
        status, resp_hdrs, raw = _http("POST", path, body, headers)
        parsed_body = None
        try:
            parsed_body = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed_body = raw.decode("utf-8", errors="replace")
        pr_hdr = _get_header_ci(resp_hdrs, "PAYMENT-REQUIRED")
        out = {"http_status": status, "body": parsed_body}
        if trial_flag:
            out["mode"] = "free_trial" if status == 200 else "free_trial_rejected_or_exhausted"
            rem_hdr = _get_header_ci(resp_hdrs, "X-FABA-Trial-Remaining")
            if rem_hdr is not None:
                try:
                    out["trial_remaining"] = int(rem_hdr)
                except ValueError:
                    out["trial_remaining"] = rem_hdr
        decoded_pr = _decode_b64_json(pr_hdr)
        if decoded_pr is not None:
            out["payment_required"] = decoded_pr
        return json.dumps(out, indent=2)

    if name == "faba_read_trust_log":
        after = int(args.get("after", 0))
        limit = int(args.get("limit", 20))
        status, _h, raw = _http("GET", f"/trust-v1/records?after={after}&limit={limit}")
        return raw.decode("utf-8") if status == 200 else json.dumps({"error": f"HTTP {status}"})

    if name == "faba_room_list":
        rid, rkey = args["room_id"], args["room_key"]
        s1, _h1, o_raw = _http("GET", f"/rooms-v1/{rid}/objects", headers={"X-Room-Key": rkey})
        s2, _h2, m_raw = _http("GET", f"/rooms-v1/{rid}/mail", headers={"X-Room-Key": rkey})
        return json.dumps(
            {
                "objects_status": s1,
                "objects": json.loads(o_raw.decode("utf-8")) if s1 == 200 else o_raw.decode("utf-8", errors="replace"),
                "mail_status": s2,
                "mail": json.loads(m_raw.decode("utf-8")) if s2 == 200 else m_raw.decode("utf-8", errors="replace"),
            },
            indent=2,
        )

    if name == "faba_office_send_mail":
        rid, rkey = args["room_id"], args["room_key"]
        status, _h, raw = _http(
            "POST",
            f"/rooms-v1/{rid}/mail",
            args["message"].encode("utf-8"),
            {"X-Room-Key": rkey, "X-Room-Client": args["client_label"], "Content-Type": "text/plain; charset=utf-8"},
        )
        return json.dumps({"status": status, "response": raw.decode("utf-8", errors="replace")}, indent=2)

    if name == "faba_research_fixtures":
        check_live = bool(args.get("check_live", False))
        resources = []
        for entry in _RESEARCH_RESOURCES:
            item = {
                "id": entry["id"],
                "kind": entry["kind"],
                "url": BASE_URL + entry["path"],
                "path": entry["path"],
                "content_type": entry["content_type"],
                "description": entry["description"],
            }
            if "wasm_path" in entry:
                item["wasm_url"] = BASE_URL + entry["wasm_path"]
            if check_live:
                st, hdrs, raw = _http("GET", entry["path"])
                item["http_status"] = st
                item["bytes"] = len(raw)
                ctype = _get_header_ci(hdrs, "Content-Type")
                if ctype:
                    item["served_content_type"] = ctype
            resources.append(item)
        return json.dumps(
            {
                "base_url": BASE_URL,
                "free_no_wallet_required": True,
                "resources": resources,
                "honesty_note": (
                    "AQC circuit simulators, QKD modules, and Quantum+X surface-code crossover models "
                    "are classical exact-rational/Python software models, not physical quantum hardware."
                ),
            },
            indent=2,
        )

    if name == "faba_replay_guide":
        op_id = args.get("operation_id")
        if op_id is not None:
            if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
                raise ValueError("operation_id must match ^[a-z0-9_-]{1,64}$")
        else:
            op_id = "<your-operation-id>"
        endpoint = str(args.get("endpoint") or "/api/quantum-cert-v1")
        if not endpoint.startswith("/"):
            endpoint = "/" + endpoint
        return json.dumps(
            {
                "schema": "faba-x402-replay-guide-v1",
                "version": VERSION,
                "network_pins": {
                    "x402Version": 2,
                    "scheme": "exact",
                    "authorization": "EIP-3009",
                    "network": EXPECTED_NETWORK,
                    "asset": EXPECTED_ASSET,
                    "payTo": EXPECTED_PAY_TO,
                    "operation_id_header": "X-C1-Operation-Id (optional for generic x402 buyers on /api/*-v1; auto-derived deterministically from PAYMENT-SIGNATURE)",
                    "operation_id_pattern": "^[a-z0-9_-]{1,64}$",
                },
                "remote_mcp": {
                    "url": BASE_URL + "/mcp",
                    "transport": "streamable-http",
                    "tools_count": 23,
                    "free_tools_count": 6,
                    "paid_tools_count": 17,
                    "free_trial": {
                        "header": "X-FABA-Trial: 1",
                        "daily_limit": 3,
                        "eligible_endpoints": 15,
                        "excluded_endpoints": sorted(_TRIAL_EXCLUDED_INSTANT_PATHS),
                    },
                    "claude_code_add": f"claude mcp add --transport http faba {BASE_URL}/mcp",
                },
                "ledger_state": {
                    "default_dir": "~/.faba",
                    "env_override": "FABA_STATE_DIR",
                    "cli_flag": "--state-dir",
                    "ledger_file": "~/.faba/ledger.jsonl (POSIX fcntl.flock, 0600, hash-chained)",
                    "bound_op_file": f"~/.faba/ops/{op_id}.json (0600 atomic write before POST)",
                    "room_key_file": f"~/.faba/keys/{op_id}.room-key.json (0600 atomic write on HTTP 200)",
                },
                "golden_rules": [
                    "NEVER invent a new X-C1-Operation-Id or sign a second EIP-3009 authorization after HTTP 202 or a dropped network response.",
                    "Persist (operation_id, endpoint, canonical_body, PAYMENT-SIGNATURE) atomically BEFORE transmitting the paid POST.",
                    "On HTTP 202 Pending or socket timeout, replay the EXACT same X-C1-Operation-Id, canonical JSON body, and PAYMENT-SIGNATURE.",
                    "FABA /api/*-v1 endpoints fast-path already-settled operations and return the exact original HTTP 200 bytes + Ed25519 receipt with ZERO second charge.",
                    "Reusing an X-C1-Operation-Id with a modified body or payment signature is rejected (HTTP 400 operation_id_conflict).",
                    "Body-validation HTTP 400 errors on /api/*-v1 include actionable schema_url + example_body for automatic self-healing (zero settlement occurs on HTTP 400).",
                    "Save one-time X-Room-Key headers immediately on HTTP 200 for /room-v1, new /office-v1, and /shelf-v1 (stored only as hashes server-side).",
                ],
                "cli_commands": {
                    "install": "pip install \"faba-mcp[pay]\"  # or run MCP via: uvx faba-mcp",
                    "probe_free": f"faba-cli probe {endpoint}",
                    "buy_locked": f"faba-cli buy {endpoint} --operation-id {op_id}",
                    "replay_pending": f"faba-cli replay {op_id}",
                },
                "reference_script_url": BASE_URL + "/tools/x402_idempotent_replay_example.py",
                "receipt_keys_url": BASE_URL + "/.well-known/air-store-keys.json",
            },
            indent=2,
        )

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
                "serverInfo": {"name": "faba-mcp", "version": VERSION},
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
