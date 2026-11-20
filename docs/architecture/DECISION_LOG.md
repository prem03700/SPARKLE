# Architecture Decision Log

| ID | Decision | Status | Date |
|---|---|---|---|
| ADR-0001 | Greenfield modular monolith with isolated workers | Accepted | 2026-11-16 |
| ADR-0002 | Local-first stack (FastAPI, React, Tauri, PWA, SQLite, Ollama) | Accepted | 2026-11-16 |
| ADR-0003 | Durable task processing with isolated workers | Accepted | 2026-11-16 |
| ADR-0004 | Proposal -> policy -> approval -> execution | Accepted | 2026-11-16 |
| ADR-0005 | SQLAlchemy + Alembic migration framework | Accepted | 2026-11-16 |
| ADR-0006 | Local browser session and loopback boundary | Accepted | 2026-11-17 |
| ADR-0007 | Explicit identity, confirmed preferences and consent ledger | Accepted | 2026-11-17 |
| ADR-0008 | Consent-gated local conversations | Accepted | 2026-11-17 |
| ADR-0009 | Idempotent conversation turns with recovery leases | Accepted | 2026-11-17 |
| ADR-0010 | User-controlled memory lifecycle | Accepted | 2026-11-17 |
| ADR-0011 | User-managed agent memory grants | Accepted | 2026-11-17 |
| ADR-0012 | Explicit memory context in orchestration | Accepted | 2026-11-17 |
| ADR-0013 | Agent-originated memory proposals | Accepted | 2026-11-17 |
| ADR-0014 | Durable Governance policy, capability grants and approvals | Accepted | 2026-11-17 |
| ADR-0015 | User-approved workspaces and explicit execution | Accepted | 2026-11-17 |
| ADR-0016 | Agent-originated governed action proposals | Accepted | 2026-11-17 |
| ADR-0017 | Local-private source and evidence knowledge store | Accepted | 2026-11-17 |


## ADR-0016 — Agent-originated governed action proposals

- **Status:** Accepted
- **Context:** Specialist agents need a constrained way to request host actions without acquiring approval or execution authority.
- **Decision:** A workflow must explicitly opt in and bind action proposals to a user-selected workspace ID and a small proposal budget. The task's trusted persisted agent identity is used; model output cannot choose the actor, workspace root, approval, or execution confirmation. Every proposed adapter must be in the agent manifest's `allowed_tools` and every adapter-declared capability must have an active user-issued grant. Adapter schemas validate parameters. Proposal idempotency keys are generated from task ID and proposal index. Proposal batches commit atomically. Proposals are persisted in Governance and remain subject to separate user approval and explicit execution confirmation. Agent manifests remain empty by default.
- **Consequences:** No agent can approve, execute, or expand its own tool permissions. Unapproved or ungranted proposals are rejected before persistence. Crash recovery can safely replay proposal persistence through deterministic idempotency keys. This release does not grant any default agent an action adapter.


## ADR-0017 — Local-private source and evidence knowledge store

- **Status:** Accepted
- **Context:** SPARKLE needs a traceable knowledge layer distinct from personal memory, with explicit source identity and claim-to-evidence links.
- **Decision:** The first Knowledge Engine release stores user-created source metadata and UTF-8 text documents locally. Documents are content-hashed, deterministically chunked with source offsets, and indexed in SQLite FTS5. Claims are separate records and must link to evidence chunks; they begin unverified and can be marked verified only by explicit user confirmation when at least one supporting evidence link exists. A dedicated, revocable `knowledge_persistence` consent is required for writes. Source deletion removes document text, chunks, FTS entries and evidence links; unsupported claims are purged and verified claims losing all supporting evidence return to unverified.
- **Consequences:** No network fetching, PDF parsing, semantic indexing, agent knowledge access, or automatic claim verification is included in this slice. The source locator is metadata only and is never fetched.
