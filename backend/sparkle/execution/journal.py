"""Durable execution journal: idempotency, replay and crash recovery.

Only *admitted* executions (those that passed validation and policy) are journalled. The journal
stores digests and outcomes, never proposal parameters. Successful results are stored so that a
retried request with the same idempotency key is replayed instead of executed twice
(at-least-once delivery requires idempotent handlers: INTEGRATION_CONTRACTS §4).

This module owns a self-contained SQLite file. If the Backend Engineer wants the table inside the
shared application database it needs an Alembic migration; see docs/architecture/EXECUTION_ENGINE.md.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sparkle.common.clock import now_iso
from sparkle.execution.contracts import ExecutionState, Idempotency

_SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    execution_id TEXT PRIMARY KEY,
    actor_key TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    proposal_digest TEXT NOT NULL,
    adapter TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    state TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    result_json TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (actor_key, idempotency_key)
);
"""

_RESUBMITTABLE = {
    ExecutionState.FAILED.value,
    ExecutionState.CANCELLED.value,
    ExecutionState.TIMED_OUT.value,
    ExecutionState.INTERRUPTED.value,
}


@dataclass(frozen=True)
class Begin:
    kind: str  # new | replay | in_progress | conflict | review_required
    attempt: int = 1
    result_json: str | None = None


@dataclass(frozen=True)
class InterruptedExecution:
    execution_id: str
    actor_key: str
    idempotency_key: str
    adapter: str
    retry_safe: bool  # True only for idempotent/conditional tools


class ExecutionJournal:
    def __init__(self, path: Path | str = ":memory:"):
        self._lock = threading.Lock()
        target = str(path)
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(target, os.O_CREAT | os.O_WRONLY, 0o600))
        self._db = sqlite3.connect(target, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if target != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    def begin(
        self,
        *,
        execution_id: str,
        actor_key: str,
        idempotency_key: str,
        digest: str,
        adapter: str,
        tool_version: str,
        idempotency: Idempotency,
    ) -> Begin:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT * FROM executions WHERE actor_key=? AND idempotency_key=?",
                    (actor_key, idempotency_key),
                ).fetchone()
                if row is None:
                    self._db.execute(
                        "INSERT INTO executions (execution_id, actor_key, idempotency_key, "
                        "proposal_digest, adapter, tool_version, state, attempt, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            execution_id,
                            actor_key,
                            idempotency_key,
                            digest,
                            adapter,
                            tool_version,
                            ExecutionState.RUNNING.value,
                            1,
                            now_iso(),
                        ),
                    )
                    self._db.execute("COMMIT")
                    return Begin("new", 1)
                if row["proposal_digest"] != digest:
                    self._db.execute("ROLLBACK")
                    return Begin("conflict")
                state = row["state"]
                if state == ExecutionState.RUNNING.value:
                    self._db.execute("ROLLBACK")
                    return Begin("in_progress")
                if state == ExecutionState.SUCCEEDED.value:
                    self._db.execute("ROLLBACK")
                    return Begin("replay", row["attempt"], row["result_json"])
                if state in _RESUBMITTABLE and idempotency is not Idempotency.NON_IDEMPOTENT:
                    attempt = row["attempt"] + 1
                    self._db.execute(
                        "UPDATE executions SET execution_id=?, state=?, attempt=?, "
                        "result_json=NULL, error_code=NULL, finished_at=NULL "
                        "WHERE actor_key=? AND idempotency_key=?",
                        (
                            execution_id,
                            ExecutionState.RUNNING.value,
                            attempt,
                            actor_key,
                            idempotency_key,
                        ),
                    )
                    self._db.execute("COMMIT")
                    return Begin("new", attempt)
                self._db.execute("ROLLBACK")
                return Begin("review_required")
            except Exception:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def finish(
        self,
        execution_id: str,
        state: ExecutionState,
        *,
        result_json: str | None = None,
        error_code: str | None = None,
    ) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE executions SET state=?, result_json=?, error_code=?, finished_at=? "
                "WHERE execution_id=?",
                (state.value, result_json, error_code, now_iso(), execution_id),
            )

    def get(self, execution_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM executions WHERE execution_id=?", (execution_id,)
            ).fetchone()
        return dict(row) if row else None

    def mark_interrupted(self, retry_safe_for: dict[str, bool]) -> list[InterruptedExecution]:
        """Flip every RUNNING row to INTERRUPTED. `retry_safe_for` maps adapter -> bool."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM executions WHERE state=?", (ExecutionState.RUNNING.value,)
            ).fetchall()
            self._db.execute(
                "UPDATE executions SET state=?, error_code=?, finished_at=? WHERE state=?",
                (
                    ExecutionState.INTERRUPTED.value,
                    "INTERRUPTED",
                    now_iso(),
                    ExecutionState.RUNNING.value,
                ),
            )
        return [
            InterruptedExecution(
                r["execution_id"],
                r["actor_key"],
                r["idempotency_key"],
                r["adapter"],
                retry_safe_for.get(r["adapter"], False),
            )
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._db.close()
