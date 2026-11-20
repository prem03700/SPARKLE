"""Tamper-evident audit log for every tool invocation.

Design rules (SECURITY_BASELINE: "Audit decision and execution attempts", "Audit records identify
actor and proposal digest without duplicating sensitive content"):
- Records carry identifiers, digests, codes, sizes and durations. Never parameter values or tool
  output. Free-text details are scalar-only, truncated and secret-redacted.
- Append-only JSON Lines, fsync'd per record, hash-chained so edits/deletions are detectable.
- `AuditSink` is a protocol: the Governance Engineer's audit service can replace this file sink.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from sparkle.common.clock import iso, utcnow

GENESIS = "0" * 64

_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(api[_-]?key|token|secret|passw(?:or)?d|authorization)\b\s*[=:]\s*\S+"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_HOME = re.compile(r"/home/[^/\s]+")


def redact(text: str, limit: int = 200) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    text = _HOME.sub("/home/[user]", text)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


def params_shape(params: dict[str, Any]) -> dict[str, Any]:
    """Describe parameters without recording any of their values."""
    try:
        size = len(json.dumps(params, default=str))
    except (TypeError, ValueError):
        size = -1
    return {"keys": sorted(str(k) for k in params)[:30], "bytes": size}


class AuditSink(Protocol):
    def record(self, event: str, **fields: Any) -> None: ...


class AuditLog:
    """File-backed hash-chained sink. Safe for concurrent use within one process."""

    def __init__(self, path: Path | str, clock: Callable[[], datetime] = utcnow):
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
        self._seq, self._last = self._tail()

    def _tail(self) -> tuple[int, str]:
        seq, last = 0, GENESIS
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    entry = json.loads(line)
                    seq, last = entry["seq"], entry["hash"]
        return seq, last

    @staticmethod
    def _clean(value: Any) -> Any:
        if isinstance(value, str):
            return redact(value)
        if isinstance(value, bool | int | float) or value is None:
            return value
        if isinstance(value, list | tuple):
            return [AuditLog._clean(v) for v in list(value)[:30]]
        if isinstance(value, dict):
            return {str(k)[:64]: AuditLog._clean(v) for k, v in list(value.items())[:30]}
        return redact(str(value))

    def record(self, event: str, **fields: Any) -> None:
        with self._lock:
            body = {
                "seq": self._seq + 1,
                "ts": iso(self._clock()),
                "event": event,
                **{k: self._clean(v) for k, v in fields.items()},
                "prev": self._last,
            }
            digest = hashlib.sha256(
                json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            line = json.dumps({**body, "hash": digest}, sort_keys=True, separators=(",", ":"))
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND)
            try:
                os.write(fd, (line + "\n").encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            self._seq, self._last = body["seq"], digest

    def entries(self) -> list[dict[str, Any]]:
        with self.path.open("r", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def verify(self) -> tuple[bool, str]:
        """Re-walk the chain. Returns (ok, detail)."""
        prev, expected_seq = GENESIS, 1
        for entry in self.entries():
            claimed = entry.pop("hash", None)
            if entry.get("prev") != prev:
                return False, f"chain broken at seq {entry.get('seq')}"
            if entry.get("seq") != expected_seq:
                return False, f"sequence gap at seq {entry.get('seq')}"
            actual = hashlib.sha256(
                json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            if actual != claimed:
                return False, f"record modified at seq {entry.get('seq')}"
            prev, expected_seq = claimed, expected_seq + 1
        return True, "ok"


class NullAudit:
    """Test double. Production wiring must never use this."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))
