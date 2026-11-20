"""SQLite-backed workflow checkpoint store; schema is owned by Alembic migrations."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from uuid import uuid4

from sparkle.core.config import settings


class WorkflowStore:
    def __init__(self, db_path: str | None = None):
        url = db_path or settings.database_url
        self.path = url.removeprefix("sqlite:///") if url.startswith("sqlite:///") else url
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @staticmethod
    def now():
        return datetime.now(UTC).isoformat()

    def create_workflow(self, workflow_id, key, goal, budget):
        now = self.now()
        with self.lock, self.connect() as connection:
            existing = connection.execute(
                "SELECT * FROM agent_workflows WHERE idempotency_key=?", (key,)
            ).fetchone()
            if existing:
                return dict(existing), False
            connection.execute(
                "INSERT INTO agent_workflows VALUES(?,?,?,?,?,?,?,?)",
                (workflow_id, key, goal, "CREATED", None, json.dumps(budget), now, now),
            )
            row = connection.execute(
                "SELECT * FROM agent_workflows WHERE workflow_id=?", (workflow_id,)
            ).fetchone()
            return dict(row), True

    def create_workflow_with_tasks(self, workflow_id, key, goal, budget, tasks):
        """Persist a workflow and its initial task graph as one atomic unit."""
        now = self.now()
        with self.lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM agent_workflows WHERE idempotency_key=?", (key,)
            ).fetchone()
            if existing:
                return dict(existing), False
            connection.execute(
                """INSERT INTO agent_workflows
                (workflow_id,idempotency_key,goal,state,result_json,budget_json,created_at,updated_at)
                VALUES(?,?,?,'QUEUED',NULL,?,?,?)""",
                (workflow_id, key, goal, json.dumps(budget), now, now),
            )
            for task in tasks:
                connection.execute(
                    """INSERT INTO agent_tasks(task_id,workflow_id,parent_task_id,agent_id,objective,
                    input_json,dependencies_json,depth,idempotency_key,state,attempt,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,'QUEUED',0,?,?)""",
                    (
                        task["task_id"],
                        workflow_id,
                        task.get("parent_task_id"),
                        task["agent_id"],
                        task["objective"],
                        json.dumps(task.get("input", {})),
                        json.dumps(task.get("dependencies", [])),
                        task["depth"],
                        task["idempotency_key"],
                        now,
                        now,
                    ),
                )
                self.event(
                    connection, task["task_id"], None, "QUEUED", "queued for worker execution"
                )
            row = connection.execute(
                "SELECT * FROM agent_workflows WHERE workflow_id=?", (workflow_id,)
            ).fetchone()
            return dict(row), True

    def add_task(self, task):
        now = self.now()
        with self.lock, self.connect() as connection:
            connection.execute(
                """INSERT INTO agent_tasks(task_id,workflow_id,parent_task_id,agent_id,objective,
                input_json,dependencies_json,depth,idempotency_key,state,attempt,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,'QUEUED',0,?,?)""",
                (
                    task["task_id"],
                    task["workflow_id"],
                    task.get("parent_task_id"),
                    task["agent_id"],
                    task["objective"],
                    json.dumps(task.get("input", {})),
                    json.dumps(task.get("dependencies", [])),
                    task["depth"],
                    task["idempotency_key"],
                    now,
                    now,
                ),
            )
            self.event(connection, task["task_id"], None, "QUEUED", "queued for worker execution")

    def event(self, connection, task_id, old_state, new_state, detail=None):
        occurred_at = self.now()
        connection.execute(
            """INSERT INTO agent_task_events(task_id,from_state,to_state,detail,occurred_at)
            VALUES(?,?,?,?,?)""",
            (task_id, old_state, new_state, detail, occurred_at),
        )
        connection.execute(
            """INSERT INTO sparkle_event_outbox
            (event_id,aggregate_id,event_type,payload_json,occurred_at,published_at,
             lease_owner,lease_expires_at,attempts)
            VALUES(?,?,?,?,?,NULL,NULL,NULL,0)""",
            (
                str(uuid4()),
                task_id,
                "workflow.task.state_changed",
                json.dumps(
                    {
                        "task_id": task_id,
                        "from_state": old_state,
                        "to_state": new_state,
                        "detail": detail,
                    }
                ),
                occurred_at,
            ),
        )

    def claim_outbox_batch(self, owner, *, limit=100, lease_seconds=30):
        """Claim unpublished events with expiring leases; delivery is at-least-once."""
        from datetime import timedelta

        now = datetime.now(UTC)
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self.lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """SELECT event_id FROM sparkle_event_outbox
                WHERE published_at IS NULL
                  AND (lease_expires_at IS NULL OR lease_expires_at < ?)
                ORDER BY occurred_at,event_id LIMIT ?""",
                (now.isoformat(), limit),
            ).fetchall()
            ids = [row["event_id"] for row in rows]
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            connection.execute(
                f"""UPDATE sparkle_event_outbox SET lease_owner=?,lease_expires_at=?,
                attempts=attempts+1 WHERE event_id IN ({placeholders}) AND published_at IS NULL""",
                (owner, expires, *ids),
            )
            claimed = connection.execute(
                f"""SELECT * FROM sparkle_event_outbox
                WHERE lease_owner=? AND event_id IN ({placeholders}) ORDER BY occurred_at,event_id""",
                (owner, *ids),
            ).fetchall()
            return [dict(row) for row in claimed]

    def acknowledge_outbox(self, event_id, owner):
        with self.lock, self.connect() as connection:
            cursor = connection.execute(
                """UPDATE sparkle_event_outbox SET published_at=?,lease_owner=NULL,
                lease_expires_at=NULL WHERE event_id=? AND lease_owner=? AND published_at IS NULL""",
                (self.now(), event_id, owner),
            )
            return cursor.rowcount == 1

    def release_outbox(self, event_id, owner):
        with self.lock, self.connect() as connection:
            cursor = connection.execute(
                """UPDATE sparkle_event_outbox SET lease_owner=NULL,lease_expires_at=NULL
                WHERE event_id=? AND lease_owner=? AND published_at IS NULL""",
                (event_id, owner),
            )
            return cursor.rowcount == 1

    def transition(self, task_id, state, *, output=None, error=None, attempt=None):
        with self.lock, self.connect() as connection:
            row = connection.execute(
                "SELECT state FROM agent_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if not row:
                raise KeyError(task_id)
            old_state = row["state"]
            connection.execute(
                """UPDATE agent_tasks SET state=?,output_json=COALESCE(?,output_json),
                error=?,attempt=COALESCE(?,attempt),updated_at=? WHERE task_id=?""",
                (
                    state,
                    json.dumps(output) if output is not None else None,
                    error,
                    attempt,
                    self.now(),
                    task_id,
                ),
            )
            self.event(connection, task_id, old_state, state, error)

    def workflow_state(self, workflow_id, state, result=None):
        with self.lock, self.connect() as connection:
            connection.execute(
                "UPDATE agent_workflows SET state=?,result_json=?,updated_at=? WHERE workflow_id=?",
                (
                    state,
                    json.dumps(result) if result is not None else None,
                    self.now(),
                    workflow_id,
                ),
            )

    def list_workflow_ids(self, *, limit=50, offset=0):
        """Return durable workflow IDs ordered by most recently updated."""
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT workflow_id FROM agent_workflows
                ORDER BY updated_at DESC, workflow_id DESC
                LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
            return [row["workflow_id"] for row in rows]

    def get(self, workflow_id):
        with self.connect() as connection:
            workflow = connection.execute(
                "SELECT * FROM agent_workflows WHERE workflow_id=?", (workflow_id,)
            ).fetchone()
            if not workflow:
                return None
            tasks = connection.execute(
                "SELECT * FROM agent_tasks WHERE workflow_id=? ORDER BY rowid",
                (workflow_id,),
            ).fetchall()
            return {"workflow": dict(workflow), "tasks": [dict(task) for task in tasks]}

    def task_state(self, task_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT state FROM agent_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            return row["state"] if row else None

    def cancel(self, workflow_id):
        now = self.now()
        with self.lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT task_id,state FROM agent_tasks WHERE workflow_id=?", (workflow_id,)
            ).fetchall()
            running = False
            for row in rows:
                if row["state"] == "RUNNING":
                    target = "CANCEL_REQUESTED"
                    running = True
                elif row["state"] in ("CREATED", "QUEUED", "FAILED"):
                    target = "CANCELLED"
                else:
                    continue
                connection.execute(
                    "UPDATE agent_tasks SET state=?,error='cancelled by user',updated_at=? WHERE task_id=?",
                    (target, now, row["task_id"]),
                )
                self.event(connection, row["task_id"], row["state"], target, "cancel requested")
            connection.execute(
                "UPDATE agent_workflows SET state=?,updated_at=? WHERE workflow_id=?",
                ("CANCEL_REQUESTED" if running else "CANCELLED", now, workflow_id),
            )

    def claim_task(self, task_id, owner, lease_seconds):
        """Atomically acquire a task lease; only one worker can win the update."""
        from datetime import timedelta

        now = datetime.now(UTC)
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self.lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state,attempt,lease_expires_at FROM agent_tasks WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if not row or row["state"] not in ("QUEUED", "FAILED"):
                return None
            cursor = connection.execute(
                """UPDATE agent_tasks SET state='RUNNING',lease_owner=?,lease_expires_at=?,
                heartbeat_at=?,attempt=attempt+1,error=NULL,updated_at=?
                WHERE task_id=? AND state IN ('QUEUED','FAILED')""",
                (owner, expires, now.isoformat(), now.isoformat(), task_id),
            )
            if cursor.rowcount != 1:
                return None
            self.event(connection, task_id, row["state"], "RUNNING", f"lease acquired by {owner}")
            result = connection.execute(
                "SELECT * FROM agent_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            return dict(result)

    def heartbeat_task(self, task_id, owner, lease_seconds):
        from datetime import timedelta

        now = datetime.now(UTC)
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self.lock, self.connect() as connection:
            cursor = connection.execute(
                """UPDATE agent_tasks SET heartbeat_at=?,lease_expires_at=?,updated_at=?
                WHERE task_id=? AND lease_owner=? AND state='RUNNING'""",
                (now.isoformat(), expires, now.isoformat(), task_id, owner),
            )
            return cursor.rowcount == 1

    def release_lease(self, task_id, owner):
        with self.lock, self.connect() as connection:
            connection.execute(
                """UPDATE agent_tasks SET lease_owner=NULL,lease_expires_at=NULL,heartbeat_at=NULL
                WHERE task_id=? AND lease_owner=?""",
                (task_id, owner),
            )

    def fail_lease(self, task_id, owner, error):
        with self.lock, self.connect() as connection:
            row = connection.execute(
                "SELECT state FROM agent_tasks WHERE task_id=? AND lease_owner=?",
                (task_id, owner),
            ).fetchone()
            if row:
                connection.execute(
                    """UPDATE agent_tasks SET state='FAILED',error=?,lease_owner=NULL,
                    lease_expires_at=NULL,heartbeat_at=NULL,updated_at=? WHERE task_id=?""",
                    (error, self.now(), task_id),
                )
                self.event(connection, task_id, row["state"], "FAILED", error)

    def recover_expired_leases(self):
        """Requeue expired workers, failing tasks whose retry budget is exhausted."""
        now = self.now()
        recovered = []
        with self.lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """SELECT t.task_id,t.attempt,w.budget_json FROM agent_tasks t
                JOIN agent_workflows w ON w.workflow_id=t.workflow_id
                WHERE t.state='RUNNING' AND t.lease_expires_at IS NOT NULL
                AND t.lease_expires_at < ?""",
                (now,),
            ).fetchall()
            for row in rows:
                task_id = row["task_id"]
                budget = json.loads(row["budget_json"])
                exhausted = row["attempt"] >= budget["max_retries"] + 1
                target = "FAILED" if exhausted else "QUEUED"
                detail = (
                    "worker lease expired; retry budget exhausted"
                    if exhausted
                    else "expired worker lease recovered"
                )
                connection.execute(
                    """UPDATE agent_tasks SET state=?,lease_owner=NULL,lease_expires_at=NULL,
                    heartbeat_at=NULL,error=?,updated_at=? WHERE task_id=?""",
                    (target, detail, now, task_id),
                )
                self.event(connection, task_id, "RUNNING", target, detail)
                recovered.append(task_id)
        return recovered
