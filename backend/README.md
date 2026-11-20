# Backend

Python/FastAPI foundation for SPARKLE Gen 4.

## Setup

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Database

SQLite defaults to `./data/sparkle.db`. Override with `SPARKLE_DATABASE_URL`.

```bash
mkdir -p data
alembic upgrade head
alembic current
```

All schema changes must be introduced as Alembic revisions. Do not edit an already-applied migration. Domain tables are added by the owning subsystem milestone.

Workflow submission persists the workflow, its complete initial task graph, and initial task events in one SQLite transaction (`BEGIN IMMEDIATE`). A failed task insert rolls back the workflow row as well; callers can safely retry with the same idempotency key. Task listing preserves insertion order so the planned root task remains first.

Revision `0005_event_outbox` adds `sparkle_event_outbox`. Task-state events are inserted into the outbox in the same transaction as their state change. `OutboxRelay` claims events with expiring leases and acknowledges successful sends. Delivery is **at least once**: publishers and consumers must deduplicate by `event_id`. A failed publisher call releases its lease for retry; process crashes are recovered when the lease expires. The relay is an internal interface and must be run by a supervised process when an external event transport is configured.

SQLite backup and restore helpers live in `sparkle.db.backup`. `backup_database(source, destination)` uses SQLite's online backup API, verifies the result with `PRAGMA integrity_check`, writes a temporary file, and atomically promotes it with owner-only permissions. `restore_database(backup, destination)` verifies the backup before atomically replacing the destination. Stop application writers before restore; restore replaces the database file and does not coordinate with live application connections. Keep backups outside the Git repository and test restoration regularly.

## Run API

```bash
uvicorn sparkle.main:app --host 127.0.0.1 --port 8000 --reload
```

Agent registry: `http://127.0.0.1:8000/api/v1/agents`  
Workflow API: `/api/v1/workflows`  
Architecture: `../docs/architecture/AGENT_ORCHESTRATION.md`  
Health: `http://127.0.0.1:8000/api/v1/health`  
OpenAPI: `http://127.0.0.1:8000/api/openapi.json`

## Tests and checks

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p anyio.pytest_plugin
python -m ruff check sparkle/orchestration sparkle/api/v1/agents.py sparkle/main.py tests/orchestration alembic/versions
python -m compileall -q sparkle
```

The host may contain unrelated global pytest plugins; plugin autoload is disabled for deterministic local runs. The AnyIO pytest plugin is loaded explicitly. One environment-dependent test may be skipped when its optional live service is unavailable. The repository-wide Ruff check currently reports two pre-existing issues outside the orchestration implementation (`sparkle/common/db.py` and `sparkle/search/fts.py`); the orchestration and integration paths above pass.
