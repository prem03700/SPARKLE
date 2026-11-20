# SPARKLE Gen 4

**Strategic Personal AI for Research, Knowledge, Learning and Execution**

A greenfield, local-first Personal AI Operating Ecosystem. The project coordinates specialist agents, maintains user-controlled personal context, conducts research, organizes knowledge and executes explicitly authorized operations.

## Current status

**Verified development foundation; not a production release.** Current implemented slices include:

- FastAPI Core, local browser session boundary, SQLite/Alembic migrations and React/Vite interface.
- Ten registered agent manifests, durable workflows, isolated task workers, dependency scheduling, leases, heartbeats, retries, cancellation and recovery.
- Explicit local identity, versioned profile updates, preferences and independent local-model, memory and knowledge consent.
- Consent-gated conversations with local-only inference, persisted messages and idempotent turn retries.
- User-controlled Memory Engine with proposals, approvals, provenance, FTS search, agent grants and content purge.
- Knowledge Engine v1 with local-private sources, UTF-8 text ingestion, SHA-256 hashes, deterministic chunks, FTS5 search, evidence-linked claims, explicit verification and source deletion.
- Durable Governance with capability grants, digest-bound approvals, append-only audit, approved workspaces and explicit execution through scoped adapters.
- Agent-originated action proposal intake behind workflow opt-in, manifest allowlists and user-issued capability grants. Agents cannot approve or execute proposals; the workflow form exposes opt-in and workspace/budget controls but keeps them disabled while all agent allowlists remain empty by default.

Latest full backend verification: **210 passed, 1 skipped** (live Ollama test). Ruff baseline checks, Python compile checks, frontend typecheck/build, OpenAPI snapshot and Alembic migration round-trip passed. See [Foundation Verification](docs/releases/FOUNDATION_VERIFICATION.md) for exact evidence and remaining release gates.

Important gaps remain: no production-ready remote/multi-user authentication, Tauri/mobile packaging, browser E2E suite, live Ollama certification, PDF/Office ingestion, web connectors, semantic knowledge retrieval, agent knowledge grants, retention automation or production deployment hardening. No SPARKLE subsystem is declared production-complete.

## Start locally

Terminal 1 — backend:

```bash
cd backend
. .venv/bin/activate
uvicorn sparkle.main:app --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 — frontend:

```bash
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173`. The Vite server proxies `/api` to the backend on port 8000.

## Repository map

- `docs/` — PRD, architecture, ADRs, governance, roadmap and release evidence.
- `contracts/` — public subsystem contract documentation and future fixtures.
- `backend/` — Python/FastAPI, Intelligence Gateway, Agent Runtime, orchestration APIs, SQLite and Alembic migrations.
- `frontend/` — React + TypeScript + Vite.
- `desktop/` — reserved for Tauri integration.
- `.github/workflows/` — backend contract, test, migration and frontend CI.

## Architecture guardrails

- Gen 4 is greenfield. Do not reuse Gen 3 implementation code.
- Modular monolith with isolated workers; no microservices without an approved ADR.
- Local-first by default; Ollama behind a provider interface.
- Private API reads and writes require an ephemeral local session token; mutations also require an allowlisted Origin. This is not remote-user authentication.
- API prefix `/api/v1`; schema changes only through Alembic migrations.
- Agents propose actions; Governance authorizes; Execution runs scoped adapters.
- No unreviewed architecture changes and no completion claims without verification.

## Engineering entry points

1. [Master PRD](docs/MASTER_PRD.md)
2. [System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)
3. [Integration Contracts](docs/architecture/INTEGRATION_CONTRACTS.md)
4. [Agent Orchestration](docs/architecture/AGENT_ORCHESTRATION.md)
5. [Architecture Decisions](docs/adr/)
6. [Roadmap](docs/engineering/ROADMAP.md)
7. [Definition of Done](docs/governance/DEFINITION_OF_DONE.md)
