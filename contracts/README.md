# Contracts

- `openapi.v1.json` is the reviewed machine-readable HTTP API contract snapshot.
- Regenerate it after an explicitly reviewed API change with `cd backend && .venv/bin/python scripts/export_openapi.py`.
- The backend test suite compares the live FastAPI schema against this snapshot to detect accidental contract drift.
- Cross-subsystem domain contracts remain documented in [Integration Contracts](../docs/architecture/INTEGRATION_CONTRACTS.md).
