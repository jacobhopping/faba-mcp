"""Self-contained pure-stdlib POSIX flock Idempotent Receipt Ledger for faba-mcp / faba-cli.

Modeled on ActionGuard's `ReceiptLedger(faba_strict_ids=True)` with zero external
dependencies (Python 3.9+ standard library only):
- Tracks every paid x402 operation by `(operation_id, endpoint, payload_sha256)` in a
  tamper-evident hash-chained JSONL ledger (`0600` permissions) protected by POSIX
  `fcntl.flock(LOCK_EX)` + in-process `threading.RLock` + `os.fsync`.
- Atomically check-and-reserves `PENDING_UNKNOWN_EFFECT` BEFORE transmitting any Base USDC
  payment authorization (`begin_operation()`).
- Unconditionally BLOCKS blind auto-retries AND fresh-`operation_id` retries carrying an
  identical `(endpoint, payload_sha256)` while an earlier attempt is `PENDING_UNKNOWN_EFFECT`
  (e.g., `HTTP 202` `PAYMENT_PENDING` or network timeout), preventing Base USDC double-spends!
- Permits safe idempotent replay ONLY via explicit `is_idempotent_replay=True` with bit-exact
  `(operation_id, endpoint, payload_sha256)`.
- Provides atomic `0600` persistence for bound x402 payment authorizations (`ops/<op_id>.json`)
  and one-time `X-Room-Key` deliverables (`keys/<op_id>.room-key.json`).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Sequence, Tuple, Union

LEDGER_SCHEMA = "faba-cli-ledger/1"
BOUND_OP_SCHEMA = "faba-cli-bound-op/1"
ROOM_KEY_SCHEMA = "faba-cli-room-key/1"
GENESIS_HASH = "0" * 64

STATE_PENDING_UNKNOWN_EFFECT = "PENDING_UNKNOWN_EFFECT"
STATE_COMMITTED = "COMMITTED"
STATE_DEFINITIVELY_FAILED = "DEFINITIVELY_FAILED"

VALID_LEDGER_STATES: FrozenSet[str] = frozenset({
    STATE_PENDING_UNKNOWN_EFFECT,
    STATE_COMMITTED,
    STATE_DEFINITIVELY_FAILED,
})

VALID_LEDGER_EVENTS: FrozenSet[str] = frozenset({
    "RECORDED",
    "RECONCILED_COMMITTED",
    "RECONCILED_FAILED",
    "RETRY_BLOCKED",
    "IDEMPOTENT_REPLAY_ALLOWED",
})

FABA_OP_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}\Z")
GENERIC_OP_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}\Z")
HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
SECRET_LEAK_RE = re.compile(
    r"(?:PAYMENT-SIGNATURE|X-Room-Key|FABA_PRIVATE_KEY|BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|0x[0-9a-fA-F]{64})",
    re.I,
)


class LedgerError(ValueError):
    """Base error for FABA CLI receipt ledger operations."""


class LedgerValidationError(LedgerError):
    """Raised on malformed operation IDs, digests, or payloads."""


class LedgerIntegrityError(LedgerError):
    """Raised when the hash-chained ledger or bound operation file is tampered or invalid."""


class PayloadMismatchError(LedgerError):
    """Raised when reusing an operation_id with a different endpoint or mutated payload."""


class DoubleSpendBlockedError(LedgerError):
    """Raised when a blind retry or duplicate-payload fresh-op_id retry is blocked."""


def canonical_json_str(value: Any) -> str:
    """Serialize to deterministic ASCII canonical JSON matching FABA wire conventions."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize to deterministic ASCII canonical JSON bytes."""
    return canonical_json_str(value).encode("ascii")


def sha256_canonical(value: Any) -> str:
    """Return lowercase 64-hex SHA-256 digest of canonical JSON."""
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Return lowercase 64-hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def utc_now_iso() -> str:
    """Return UTC ISO-8601 timestamp with second precision."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_operation_id(op_id: Any, *, faba_strict: bool = True) -> str:
    if not isinstance(op_id, str):
        raise LedgerValidationError("operation_id must be a string.")
    rx = FABA_OP_ID_RE if faba_strict else GENERIC_OP_ID_RE
    if not rx.match(op_id):
        pat = "^[a-z0-9_-]{1,64}$" if faba_strict else "^[A-Za-z0-9_.:-]{1,128}$"
        raise LedgerValidationError(f"Invalid operation_id {op_id!r}: must match {pat}.")
    return op_id


def validate_hex64(val: Any, label: str) -> str:
    if not isinstance(val, str) or not HEX64_RE.match(val):
        raise LedgerValidationError(f"{label} must be a 64-character lowercase hex string.")
    return val


def validate_non_empty_str(val: Any, label: str, *, max_len: int = 256) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise LedgerValidationError(f"{label} must be a non-empty string of at most {max_len} chars.")
    return val


def validate_http_status(http_status: Optional[int]) -> Optional[int]:
    if http_status is None:
        return None
    if isinstance(http_status, bool) or not isinstance(http_status, int) or not (100 <= http_status <= 599):
        raise LedgerValidationError("http_status must be None or an integer in 100..599.")
    return http_status


def assert_no_secret_leak(text: str, label: str = "text") -> None:
    if SECRET_LEAK_RE.search(text):
        raise LedgerValidationError(f"Refusing to write potential secret material into {label}.")


def ensure_private_dir(path: Path) -> Path:
    """Create directory with owner-only 0700 permissions."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def atomic_write_private_bytes(target: Path, data: bytes, *, mode: int = 0o600) -> Path:
    """Atomically write bytes to `target` with `mode` (default 0600) and fsync."""
    ensure_private_dir(target.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, mode)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(target))
        try:
            os.chmod(target, mode)
        except OSError:
            pass
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def atomic_write_private_json(target: Path, payload: Dict[str, Any], *, mode: int = 0o600) -> Path:
    """Atomically write pretty-printed UTF-8 JSON to `target` with 0600 permissions."""
    encoded = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")
    return atomic_write_private_bytes(target, encoded, mode=mode)


@dataclass(frozen=True)
class OperationRecord:
    """Authoritative state of one operation_id in the ledger."""

    operation_id: str
    endpoint: str
    payload_sha256: str
    state: str
    receipt_digest: Optional[str]
    http_status: Optional[int]
    last_seq: int
    last_entry_hash: str
    updated_utc: str
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "endpoint": self.endpoint,
            "payload_sha256": self.payload_sha256,
            "state": self.state,
            "receipt_digest": self.receipt_digest,
            "http_status": self.http_status,
            "last_seq": self.last_seq,
            "last_entry_hash": self.last_entry_hash,
            "updated_utc": self.updated_utc,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class LedgerEntry:
    """One immutable hash-chained JSONL entry."""

    schema: str
    seq: int
    timestamp_utc: str
    operation_id: str
    endpoint: str
    payload_sha256: str
    state: str
    event: str
    receipt_digest: Optional[str]
    http_status: Optional[int]
    reason: str
    prev_hash: str
    entry_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "seq": self.seq,
            "timestamp_utc": self.timestamp_utc,
            "operation_id": self.operation_id,
            "endpoint": self.endpoint,
            "payload_sha256": self.payload_sha256,
            "state": self.state,
            "event": self.event,
            "receipt_digest": self.receipt_digest,
            "http_status": self.http_status,
            "reason": self.reason,
            "prev_hash": self.prev_hash,
            "entry_hash": self.entry_hash,
        }

    def to_canonical_jsonl(self) -> str:
        return canonical_json_str(self.to_dict())


@dataclass(frozen=True)
class DispatchPolicyResult:
    """Decision returned by ReceiptLedger.evaluate_dispatch() or begin_operation()."""

    allowed: bool
    decision: str
    operation_id: str
    payload_sha256: str
    existing_state: Optional[str]
    reason: str
    is_idempotent_replay: bool = False
    do_not_resign: bool = False
    cached_receipt_digest: Optional[str] = None
    conflicting_operation_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "operation_id": self.operation_id,
            "payload_sha256": self.payload_sha256,
            "existing_state": self.existing_state,
            "reason": self.reason,
            "is_idempotent_replay": self.is_idempotent_replay,
            "do_not_resign": self.do_not_resign,
            "cached_receipt_digest": self.cached_receipt_digest,
            "conflicting_operation_id": self.conflicting_operation_id,
        }


@dataclass(frozen=True)
class LedgerVerificationResult:
    """Result of verifying a hash-chained JSONL ledger."""

    valid: bool
    entry_count: int
    head_hash: str
    errors: Tuple[str, ...]
    operations: Dict[str, OperationRecord]


def _resolve_payload_digest(payload: Any = None, payload_sha256: Optional[str] = None) -> str:
    if payload is None and payload_sha256 is None:
        raise LedgerValidationError("Either payload or payload_sha256 must be provided.")
    if payload_sha256 is not None:
        validate_hex64(payload_sha256, "payload_sha256")
    if payload is not None:
        computed = sha256_canonical(payload)
        if payload_sha256 is not None and computed != payload_sha256:
            raise LedgerValidationError(
                f"payload_sha256 mismatch: provided {payload_sha256} != computed {computed}."
            )
        return computed
    assert payload_sha256 is not None
    return payload_sha256


def verify_ledger_jsonl(source: Union[str, Path, Sequence[str]]) -> LedgerVerificationResult:
    """Independently verify a canonical tamper-evident hash-chained JSONL ledger."""
    lines: List[str]
    if isinstance(source, Path):
        if not source.exists():
            return LedgerVerificationResult(
                valid=False,
                entry_count=0,
                head_hash=GENESIS_HASH,
                errors=(f"ledger file does not exist: {source}",),
                operations={},
            )
        lines = source.read_text(encoding="utf-8").splitlines()
    elif isinstance(source, str):
        p = Path(source)
        if p.exists() and p.is_file():
            lines = p.read_text(encoding="utf-8").splitlines()
        else:
            lines = source.splitlines()
    elif isinstance(source, Sequence):
        lines = [str(x) for x in source]
    else:
        raise LedgerValidationError("verify_ledger_jsonl expects a Path, str, or sequence of lines.")

    errors: List[str] = []
    ops: Dict[str, OperationRecord] = {}
    expected_seq = 1
    expected_prev = GENESIS_HASH
    count = 0

    required_keys = {
        "schema",
        "seq",
        "timestamp_utc",
        "operation_id",
        "endpoint",
        "payload_sha256",
        "state",
        "event",
        "receipt_digest",
        "http_status",
        "reason",
        "prev_hash",
        "entry_hash",
    }

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            errors.append(f"line {line_no}: blank line forbidden in canonical JSONL ledger")
            continue
        try:
            obj = json.loads(stripped)
        except ValueError as exc:
            errors.append(f"line {line_no}: malformed JSON ({exc})")
            continue
        if not isinstance(obj, dict):
            errors.append(f"line {line_no}: entry must be a JSON object")
            continue

        if set(obj.keys()) != required_keys:
            errors.append(f"line {line_no}: schema key mismatch")
            continue
        if obj["schema"] != LEDGER_SCHEMA:
            errors.append(f"line {line_no}: unexpected schema {obj['schema']!r}")
            continue

        seq = obj["seq"]
        if isinstance(seq, bool) or not isinstance(seq, int) or seq != expected_seq:
            errors.append(f"line {line_no}: expected seq {expected_seq}, got {seq!r}")
            continue
        if obj["prev_hash"] != expected_prev:
            errors.append(f"line {line_no}: prev_hash mismatch")
            continue

        entry_hash = obj["entry_hash"]
        body_without_hash = {k: v for k, v in obj.items() if k != "entry_hash"}
        recomputed = sha256_canonical(body_without_hash)
        if not isinstance(entry_hash, str) or recomputed != entry_hash:
            errors.append(f"line {line_no}: entry_hash tampered")
            continue

        state = obj["state"]
        event = obj["event"]
        if state not in VALID_LEDGER_STATES or event not in VALID_LEDGER_EVENTS:
            errors.append(f"line {line_no}: invalid state/event ({state!r}, {event!r})")
            continue

        op_id = obj["operation_id"]
        endpoint = obj["endpoint"]
        payload_sha = obj["payload_sha256"]
        receipt_digest = obj["receipt_digest"]
        try:
            validate_operation_id(op_id, faba_strict=False)
            validate_non_empty_str(endpoint, "endpoint", max_len=128)
            validate_hex64(payload_sha, "payload_sha256")
            if receipt_digest is not None:
                validate_hex64(receipt_digest, "receipt_digest")
            validate_http_status(obj["http_status"])
        except LedgerValidationError as exc:
            errors.append(f"line {line_no}: field validation failed ({exc})")
            continue

        if state == STATE_COMMITTED and receipt_digest is None:
            errors.append(f"line {line_no}: COMMITTED entry must include receipt_digest")
            continue

        prev_rec = ops.get(op_id)
        if prev_rec is not None:
            if event in ("RETRY_BLOCKED", "IDEMPOTENT_REPLAY_ALLOWED"):
                if state != prev_rec.state:
                    errors.append(f"line {line_no}: audit event {event} altered state")
                    continue
            else:
                if prev_rec.payload_sha256 != payload_sha or prev_rec.endpoint != endpoint:
                    errors.append(f"line {line_no}: operation {op_id!r} mutated endpoint or payload_sha256")
                    continue
                if prev_rec.state in (STATE_COMMITTED, STATE_DEFINITIVELY_FAILED):
                    errors.append(f"line {line_no}: illegal transition out of terminal state {prev_rec.state}")
                    continue
                if prev_rec.state == STATE_PENDING_UNKNOWN_EFFECT and state == STATE_PENDING_UNKNOWN_EFFECT:
                    errors.append(f"line {line_no}: duplicate PENDING_UNKNOWN_EFFECT for {op_id!r}")
                    continue

        if event not in ("RETRY_BLOCKED", "IDEMPOTENT_REPLAY_ALLOWED") or prev_rec is None:
            ops[op_id] = OperationRecord(
                operation_id=op_id,
                endpoint=endpoint,
                payload_sha256=payload_sha,
                state=state,
                receipt_digest=receipt_digest,
                http_status=obj["http_status"],
                last_seq=seq,
                last_entry_hash=entry_hash,
                updated_utc=str(obj["timestamp_utc"]),
                reason=str(obj["reason"]),
            )

        expected_prev = entry_hash
        expected_seq += 1
        count += 1

    return LedgerVerificationResult(
        valid=len(errors) == 0,
        entry_count=count,
        head_hash=expected_prev,
        errors=tuple(errors),
        operations=ops,
    )


class ReceiptLedger:
    """Multi-process-safe POSIX flock idempotent ledger preventing x402 double-spends."""

    def __init__(
        self,
        log_path: Optional[Union[str, Path]] = None,
        *,
        faba_strict_ids: bool = True,
    ) -> None:
        self._log_path: Optional[Path] = Path(log_path) if log_path is not None else None
        self._lock_path: Optional[Path] = (
            Path(str(self._log_path) + ".lock") if self._log_path is not None else None
        )
        self._faba_strict_ids = bool(faba_strict_ids)
        self._thread_lock = threading.RLock()
        self._entries: List[LedgerEntry] = []
        self._operations: Dict[str, OperationRecord] = {}
        self._head_hash: str = GENESIS_HASH
        self._synced_stat: Optional[Tuple[int, int]] = None

        if self._log_path is not None:
            with self._exclusive_lock():
                self._sync_from_disk_locked(force=True)

    @contextmanager
    def _exclusive_lock(self) -> Iterator[None]:
        with self._thread_lock:
            if self._lock_path is None:
                yield
                return
            ensure_private_dir(self._lock_path.parent)
            fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            try:
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _sync_from_disk_locked(self, *, force: bool = False) -> None:
        if self._log_path is None:
            return
        if not self._log_path.exists():
            if self._synced_stat is not None and self._entries:
                raise LedgerIntegrityError(f"Ledger file {self._log_path} disappeared externally.")
            return
        st = self._log_path.stat()
        cur_stat = (st.st_size, st.st_mtime_ns)
        if not force and self._synced_stat == cur_stat:
            return
        if self._synced_stat is not None and st.st_size < self._synced_stat[0]:
            raise LedgerIntegrityError(
                f"Ledger file {self._log_path} was truncated externally ({st.st_size} < {self._synced_stat[0]} bytes)."
            )

        verification = verify_ledger_jsonl(self._log_path)
        if not verification.valid:
            raise LedgerIntegrityError(
                f"Ledger {self._log_path} failed integrity check: {'; '.join(verification.errors)}"
            )
        lines = self._log_path.read_text(encoding="utf-8").splitlines()
        loaded: List[LedgerEntry] = []
        for line in lines:
            obj = json.loads(line)
            loaded.append(
                LedgerEntry(
                    schema=obj["schema"],
                    seq=obj["seq"],
                    timestamp_utc=obj["timestamp_utc"],
                    operation_id=obj["operation_id"],
                    endpoint=obj["endpoint"],
                    payload_sha256=obj["payload_sha256"],
                    state=obj["state"],
                    event=obj["event"],
                    receipt_digest=obj["receipt_digest"],
                    http_status=obj["http_status"],
                    reason=obj["reason"],
                    prev_hash=obj["prev_hash"],
                    entry_hash=obj["entry_hash"],
                )
            )
        self._entries = loaded
        self._operations = dict(verification.operations)
        self._head_hash = verification.head_hash
        self._synced_stat = cur_stat

    def get(self, operation_id: str) -> Optional[OperationRecord]:
        validate_operation_id(operation_id, faba_strict=self._faba_strict_ids)
        with self._exclusive_lock():
            self._sync_from_disk_locked()
            return self._operations.get(operation_id)

    def pending_operations(self) -> List[OperationRecord]:
        with self._exclusive_lock():
            self._sync_from_disk_locked()
            return [r for r in self._operations.values() if r.state == STATE_PENDING_UNKNOWN_EFFECT]

    def _append_entry_locked(
        self,
        *,
        operation_id: str,
        endpoint: str,
        payload_sha256: str,
        state: str,
        event: str,
        receipt_digest: Optional[str],
        http_status: Optional[int],
        reason: str,
        update_operation: bool,
    ) -> LedgerEntry:
        assert_no_secret_leak(reason, "ledger reason")
        seq = len(self._entries) + 1
        ts = utc_now_iso()
        body: Dict[str, Any] = {
            "schema": LEDGER_SCHEMA,
            "seq": seq,
            "timestamp_utc": ts,
            "operation_id": operation_id,
            "endpoint": endpoint,
            "payload_sha256": payload_sha256,
            "state": state,
            "event": event,
            "receipt_digest": receipt_digest,
            "http_status": http_status,
            "reason": reason[:512],
            "prev_hash": self._head_hash,
        }
        entry_hash = sha256_canonical(body)
        entry = LedgerEntry(
            schema=LEDGER_SCHEMA,
            seq=seq,
            timestamp_utc=ts,
            operation_id=operation_id,
            endpoint=endpoint,
            payload_sha256=payload_sha256,
            state=state,
            event=event,
            receipt_digest=receipt_digest,
            http_status=http_status,
            reason=reason[:512],
            prev_hash=self._head_hash,
            entry_hash=entry_hash,
        )

        if self._log_path is not None:
            ensure_private_dir(self._log_path.parent)
            line = (entry.to_canonical_jsonl() + "\n").encode("utf-8")
            fd = os.open(str(self._log_path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            try:
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "wb") as fh:
                    fh.write(line)
                    fh.flush()
                    os.fsync(fh.fileno())
            except BaseException:
                raise
            st = self._log_path.stat()
            self._synced_stat = (st.st_size, st.st_mtime_ns)

        self._entries.append(entry)
        self._head_hash = entry_hash
        if update_operation:
            self._operations[operation_id] = OperationRecord(
                operation_id=operation_id,
                endpoint=endpoint,
                payload_sha256=payload_sha256,
                state=state,
                receipt_digest=receipt_digest,
                http_status=http_status,
                last_seq=seq,
                last_entry_hash=entry_hash,
                updated_utc=ts,
                reason=reason[:512],
            )
        return entry

    def _evaluate_dispatch_locked(
        self,
        operation_id: str,
        endpoint: str,
        digest: str,
        *,
        is_idempotent_replay: bool,
        audit_decision: bool,
    ) -> DispatchPolicyResult:
        existing = self._operations.get(operation_id)
        if existing is not None:
            if existing.endpoint != endpoint:
                if audit_decision:
                    self._append_entry_locked(
                        operation_id=operation_id,
                        endpoint=existing.endpoint,
                        payload_sha256=digest,
                        state=existing.state,
                        event="RETRY_BLOCKED",
                        receipt_digest=existing.receipt_digest,
                        http_status=existing.http_status,
                        reason=f"blocked: endpoint mismatch ({endpoint} != {existing.endpoint})",
                        update_operation=False,
                    )
                return DispatchPolicyResult(
                    allowed=False,
                    decision="ENDPOINT_MISMATCH",
                    operation_id=operation_id,
                    payload_sha256=digest,
                    existing_state=existing.state,
                    reason=f"operation_id {operation_id!r} is bound to {existing.endpoint!r}, not {endpoint!r}",
                )

            if existing.payload_sha256 != digest:
                if audit_decision:
                    self._append_entry_locked(
                        operation_id=operation_id,
                        endpoint=endpoint,
                        payload_sha256=digest,
                        state=existing.state,
                        event="RETRY_BLOCKED",
                        receipt_digest=existing.receipt_digest,
                        http_status=existing.http_status,
                        reason="blocked: payload_sha256 mismatch on existing operation_id",
                        update_operation=False,
                    )
                return DispatchPolicyResult(
                    allowed=False,
                    decision="PAYLOAD_MISMATCH",
                    operation_id=operation_id,
                    payload_sha256=digest,
                    existing_state=existing.state,
                    reason=(
                        f"operation_id {operation_id!r} already bound to payload {existing.payload_sha256[:12]}; "
                        f"refusing mutated payload {digest[:12]}"
                    ),
                )

            if existing.state == STATE_PENDING_UNKNOWN_EFFECT:
                if not is_idempotent_replay:
                    if audit_decision:
                        self._append_entry_locked(
                            operation_id=operation_id,
                            endpoint=endpoint,
                            payload_sha256=digest,
                            state=existing.state,
                            event="RETRY_BLOCKED",
                            receipt_digest=None,
                            http_status=existing.http_status,
                            reason="blocked: blind auto-retry forbidden on PENDING_UNKNOWN_EFFECT",
                            update_operation=False,
                        )
                    return DispatchPolicyResult(
                        allowed=False,
                        decision="BLIND_RETRY_BLOCKED_UNKNOWN_EFFECT",
                        operation_id=operation_id,
                        payload_sha256=digest,
                        existing_state=existing.state,
                        reason=(
                            f"BLOCKED: operation {operation_id!r} is PENDING_UNKNOWN_EFFECT (HTTP 202 / uncertain). "
                            f"Do NOT re-sign; run `faba-cli replay {operation_id}`."
                        ),
                        conflicting_operation_id=operation_id,
                    )
                if audit_decision:
                    self._append_entry_locked(
                        operation_id=operation_id,
                        endpoint=endpoint,
                        payload_sha256=digest,
                        state=existing.state,
                        event="IDEMPOTENT_REPLAY_ALLOWED",
                        receipt_digest=None,
                        http_status=existing.http_status,
                        reason="allowed: exact idempotent replay on identical (operation_id, endpoint, payload_sha256)",
                        update_operation=False,
                    )
                return DispatchPolicyResult(
                    allowed=True,
                    decision="ALLOW_IDEMPOTENT_REPLAY",
                    operation_id=operation_id,
                    payload_sha256=digest,
                    existing_state=existing.state,
                    reason="exact bound replay permitted; reuse saved PAYMENT-SIGNATURE without re-signing",
                    is_idempotent_replay=True,
                    do_not_resign=True,
                )

            if existing.state == STATE_COMMITTED:
                decision = "ALREADY_COMMITTED_USE_CACHED" if is_idempotent_replay else "ALREADY_COMMITTED_NO_REEXEC"
                if audit_decision and not is_idempotent_replay:
                    self._append_entry_locked(
                        operation_id=operation_id,
                        endpoint=endpoint,
                        payload_sha256=digest,
                        state=existing.state,
                        event="RETRY_BLOCKED",
                        receipt_digest=existing.receipt_digest,
                        http_status=existing.http_status,
                        reason="blocked: operation already COMMITTED; refusing duplicate payment",
                        update_operation=False,
                    )
                return DispatchPolicyResult(
                    allowed=False,
                    decision=decision,
                    operation_id=operation_id,
                    payload_sha256=digest,
                    existing_state=existing.state,
                    reason=f"operation {operation_id!r} is already COMMITTED (receipt {existing.receipt_digest})",
                    is_idempotent_replay=is_idempotent_replay,
                    cached_receipt_digest=existing.receipt_digest,
                )

            return DispatchPolicyResult(
                allowed=False,
                decision="PRIOR_DEFINITIVE_FAILURE_USE_NEW_OP_ID",
                operation_id=operation_id,
                payload_sha256=digest,
                existing_state=existing.state,
                reason=f"operation {operation_id!r} is DEFINITIVELY_FAILED; start a fresh operation_id",
                is_idempotent_replay=is_idempotent_replay,
            )

        # Cross-operation double-spend protection: block fresh op_id if identical payload is pending!
        for rec in self._operations.values():
            if (
                rec.state == STATE_PENDING_UNKNOWN_EFFECT
                and rec.endpoint == endpoint
                and rec.payload_sha256 == digest
            ):
                if audit_decision:
                    self._append_entry_locked(
                        operation_id=rec.operation_id,
                        endpoint=rec.endpoint,
                        payload_sha256=digest,
                        state=rec.state,
                        event="RETRY_BLOCKED",
                        receipt_digest=None,
                        http_status=rec.http_status,
                        reason=(
                            f"blocked: fresh operation_id {operation_id} duplicates pending {rec.operation_id}"
                        ),
                        update_operation=False,
                    )
                return DispatchPolicyResult(
                    allowed=False,
                    decision="DUPLICATE_PAYLOAD_WHILE_PENDING",
                    operation_id=operation_id,
                    payload_sha256=digest,
                    existing_state=STATE_PENDING_UNKNOWN_EFFECT,
                    reason=(
                        f"DOUBLE-SPEND BLOCKED: fresh operation_id {operation_id!r} duplicates payload_sha256 "
                        f"of unresolved pending operation {rec.operation_id!r} on {endpoint}. "
                        f"Run `faba-cli replay {rec.operation_id}` instead of paying again!"
                    ),
                    conflicting_operation_id=rec.operation_id,
                )

        if is_idempotent_replay:
            return DispatchPolicyResult(
                allowed=False,
                decision="UNKNOWN_REPLAY_OPERATION_ID",
                operation_id=operation_id,
                payload_sha256=digest,
                existing_state=None,
                reason=f"cannot replay unknown operation_id {operation_id!r}",
                is_idempotent_replay=True,
            )

        return DispatchPolicyResult(
            allowed=True,
            decision="ALLOW_NEW_EXECUTION",
            operation_id=operation_id,
            payload_sha256=digest,
            existing_state=None,
            reason="fresh operation permitted",
        )

    def evaluate_dispatch(
        self,
        operation_id: str,
        endpoint: str,
        payload: Any = None,
        *,
        payload_sha256: Optional[str] = None,
        is_idempotent_replay: bool = False,
        audit_decision: bool = True,
    ) -> DispatchPolicyResult:
        validate_operation_id(operation_id, faba_strict=self._faba_strict_ids)
        validate_non_empty_str(endpoint, "endpoint", max_len=128)
        if not isinstance(is_idempotent_replay, bool):
            raise LedgerValidationError("is_idempotent_replay must be a bool.")
        digest = _resolve_payload_digest(payload, payload_sha256)
        with self._exclusive_lock():
            self._sync_from_disk_locked()
            return self._evaluate_dispatch_locked(
                operation_id,
                endpoint,
                digest,
                is_idempotent_replay=is_idempotent_replay,
                audit_decision=audit_decision,
            )

    def begin_operation(
        self,
        operation_id: str,
        endpoint: str,
        payload: Any = None,
        *,
        payload_sha256: Optional[str] = None,
        is_idempotent_replay: bool = False,
        http_status: Optional[int] = None,
        reason: str = "write-ahead reservation: PENDING_UNKNOWN_EFFECT before x402 payment",
    ) -> Tuple[DispatchPolicyResult, Optional[LedgerEntry]]:
        """Atomically check AND write-ahead reserve PENDING_UNKNOWN_EFFECT under one flock."""
        validate_operation_id(operation_id, faba_strict=self._faba_strict_ids)
        validate_non_empty_str(endpoint, "endpoint", max_len=128)
        validate_non_empty_str(reason, "reason", max_len=512)
        if not isinstance(is_idempotent_replay, bool):
            raise LedgerValidationError("is_idempotent_replay must be a bool.")
        validate_http_status(http_status)
        digest = _resolve_payload_digest(payload, payload_sha256)

        with self._exclusive_lock():
            self._sync_from_disk_locked()
            res = self._evaluate_dispatch_locked(
                operation_id,
                endpoint,
                digest,
                is_idempotent_replay=is_idempotent_replay,
                audit_decision=True,
            )
            if res.allowed and res.decision == "ALLOW_NEW_EXECUTION":
                entry = self._append_entry_locked(
                    operation_id=operation_id,
                    endpoint=endpoint,
                    payload_sha256=digest,
                    state=STATE_PENDING_UNKNOWN_EFFECT,
                    event="RECORDED",
                    receipt_digest=None,
                    http_status=http_status,
                    reason=reason,
                    update_operation=True,
                )
                return res, entry
            return res, None

    def record_committed(
        self,
        operation_id: str,
        endpoint: str,
        payload: Any = None,
        *,
        receipt_digest: str,
        payload_sha256: Optional[str] = None,
        http_status: Optional[int] = 200,
        reason: str = "x402 operation committed with HTTP 200 receipt",
    ) -> LedgerEntry:
        validate_operation_id(operation_id, faba_strict=self._faba_strict_ids)
        validate_non_empty_str(endpoint, "endpoint", max_len=128)
        validate_hex64(receipt_digest, "receipt_digest")
        validate_non_empty_str(reason, "reason", max_len=512)
        validate_http_status(http_status)
        digest = _resolve_payload_digest(payload, payload_sha256)

        with self._exclusive_lock():
            self._sync_from_disk_locked()
            existing = self._operations.get(operation_id)
            if existing is not None:
                if existing.payload_sha256 != digest or existing.endpoint != endpoint:
                    raise PayloadMismatchError(
                        f"Cannot commit {operation_id!r} with mismatched endpoint or payload_sha256."
                    )
                if existing.state != STATE_PENDING_UNKNOWN_EFFECT:
                    raise LedgerIntegrityError(
                        f"Illegal transition {existing.state} -> COMMITTED for {operation_id!r}."
                    )
                event = "RECONCILED_COMMITTED"
            else:
                event = "RECORDED"

            return self._append_entry_locked(
                operation_id=operation_id,
                endpoint=endpoint,
                payload_sha256=digest,
                state=STATE_COMMITTED,
                event=event,
                receipt_digest=receipt_digest,
                http_status=http_status,
                reason=reason,
                update_operation=True,
            )

    def record_definitively_failed(
        self,
        operation_id: str,
        endpoint: str,
        payload: Any = None,
        *,
        payload_sha256: Optional[str] = None,
        http_status: Optional[int] = None,
        reason: str = "definitively failed prior to payment settlement",
    ) -> LedgerEntry:
        validate_operation_id(operation_id, faba_strict=self._faba_strict_ids)
        validate_non_empty_str(endpoint, "endpoint", max_len=128)
        validate_non_empty_str(reason, "reason", max_len=512)
        validate_http_status(http_status)
        digest = _resolve_payload_digest(payload, payload_sha256)

        with self._exclusive_lock():
            self._sync_from_disk_locked()
            existing = self._operations.get(operation_id)
            if existing is not None:
                if existing.payload_sha256 != digest or existing.endpoint != endpoint:
                    raise PayloadMismatchError(
                        f"Cannot fail {operation_id!r} with mismatched endpoint or payload_sha256."
                    )
                if existing.state != STATE_PENDING_UNKNOWN_EFFECT:
                    raise LedgerIntegrityError(
                        f"Illegal transition {existing.state} -> DEFINITIVELY_FAILED for {operation_id!r}."
                    )
                event = "RECONCILED_FAILED"
            else:
                event = "RECORDED"

            return self._append_entry_locked(
                operation_id=operation_id,
                endpoint=endpoint,
                payload_sha256=digest,
                state=STATE_DEFINITIVELY_FAILED,
                event=event,
                receipt_digest=None,
                http_status=http_status,
                reason=reason,
                update_operation=True,
            )

    def verify_integrity(self) -> LedgerVerificationResult:
        with self._exclusive_lock():
            if self._log_path is not None and self._log_path.exists():
                return verify_ledger_jsonl(self._log_path)
            return verify_ledger_jsonl([e.to_canonical_jsonl() for e in self._entries])


def save_bound_operation(
    state_dir: Path,
    *,
    operation_id: str,
    endpoint: str,
    body: Dict[str, Any],
    payload_sha256: str,
    payment_signature: str,
    state: str,
    http_status: Optional[int] = None,
    out_path: Optional[str] = None,
    room_key_path: Optional[str] = None,
    receipt_digest: Optional[str] = None,
) -> Path:
    """Atomically save a bound payment authorization record with strict 0600 permissions."""
    validate_operation_id(operation_id, faba_strict=True)
    validate_hex64(payload_sha256, "payload_sha256")
    ops_dir = ensure_private_dir(state_dir / "ops")
    target = ops_dir / f"{operation_id}.json"
    record: Dict[str, Any] = {
        "schema": BOUND_OP_SCHEMA,
        "operation_id": operation_id,
        "endpoint": endpoint,
        "payload_sha256": payload_sha256,
        "body": body,
        "payment_signature": payment_signature,
        "state": state,
        "http_status": http_status,
        "out_path": out_path,
        "room_key_path": room_key_path,
        "receipt_digest": receipt_digest,
        "updated_utc": utc_now_iso(),
    }
    return atomic_write_private_json(target, record, mode=0o600)


def load_bound_operation(state_dir: Path, operation_id: str) -> Dict[str, Any]:
    """Load and verify a saved bound operation record (checks canonical payload_sha256!)."""
    validate_operation_id(operation_id, faba_strict=True)
    target = state_dir / "ops" / f"{operation_id}.json"
    if not target.is_file():
        raise FileNotFoundError(f"No bound operation record found for {operation_id!r} at {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != BOUND_OP_SCHEMA:
        raise LedgerIntegrityError(f"Malformed bound operation record at {target}")
    if data.get("operation_id") != operation_id:
        raise LedgerIntegrityError(f"Bound operation_id mismatch in {target}")
    stored_sha = data.get("payload_sha256")
    validate_hex64(stored_sha, "payload_sha256")
    recomputed = sha256_canonical(data.get("body"))
    if recomputed != stored_sha:
        raise LedgerIntegrityError(
            f"Bound operation {operation_id!r} body was tampered on disk "
            f"(stored {stored_sha[:12]} != recomputed {recomputed[:12]})."
        )
    if not isinstance(data.get("payment_signature"), str) or not data["payment_signature"].strip():
        raise LedgerIntegrityError(f"Bound operation {operation_id!r} missing payment_signature.")
    if not isinstance(data.get("endpoint"), str) or not data["endpoint"].startswith("/"):
        raise LedgerIntegrityError(f"Bound operation {operation_id!r} has invalid endpoint.")
    return data


def persist_one_time_room_key(
    state_dir: Path,
    *,
    operation_id: str,
    endpoint: str,
    room_key: str,
    room_id: Optional[str] = None,
) -> Path:
    """Atomically persist a one-time X-Room-Key with 0600 permissions so crashes never lose it."""
    validate_operation_id(operation_id, faba_strict=True)
    validate_non_empty_str(room_key, "room_key", max_len=256)
    keys_dir = ensure_private_dir(state_dir / "keys")
    target = keys_dir / f"{operation_id}.room-key.json"
    record: Dict[str, Any] = {
        "schema": ROOM_KEY_SCHEMA,
        "operation_id": operation_id,
        "endpoint": endpoint,
        "room_id": room_id,
        "room_key": room_key,
        "room_key_sha256": sha256_bytes(room_key.encode("utf-8")),
        "saved_utc": utc_now_iso(),
    }
    return atomic_write_private_json(target, record, mode=0o600)
