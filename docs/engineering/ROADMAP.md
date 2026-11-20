# Engineering Roadmap

- **Document ID:** SPK-ROADMAP-001
- **Version:** 0.2.0
- **Baseline date:** 2026-11-16

## Phase 0 — Governance and repository baseline
Deliverables: standalone Git root, repository layout, Master PRD, architecture, ADRs, integration contracts, role matrix, test strategy, CI baseline.
Exit: documentation reviewed; clean reproducible setup; CI pipeline defined; backend smoke tests pass.

## Phase 1 — Core platform
Deliverables: configuration, structured logging/correlation IDs, API v1 conventions, SQLite connection lifecycle, Alembic migration framework, health/readiness, error envelope, CI.
Exit: clean install/start/test; empty-database migration; migration consistency checks; API contract snapshot; frontend scaffold.

## Phase 2 — Identity and governed interaction
Deliverables: local user identity/preferences, consent and sensitivity metadata, authentication/origin boundary, task submission/status, conversation persistence, local Ollama adapter.
Exit: no identity overwrite without user intent; Ollama unavailable is surfaced honestly; prompt injection tests; policy tests.

## Phase 3 — Durable orchestration and runtime
Deliverables: task state machine, leases, worker supervisor, isolated agent process, budgets, cancellation, retry and recovery.
Exit: kill/restart worker recovery, duplicate delivery/idempotency tests, resource and timeout enforcement.

## Phase 4 — Memory and knowledge
Deliverables: user-reviewable memory lifecycle, local-private source registry, UTF-8 text ingestion, provenance-preserving chunks, FTS5 keyword retrieval, evidence-linked claims and explicit claim verification.
Exit: export/delete tests, source traceability, conflicting facts visible, retrieved content cannot override system policy.

## Phase 5 — Research and specialist agents
Deliverables: research planner, source connectors, specialist agent registry, structured outputs, evidence synthesis and evaluation.
Exit: output claims trace to evidence or are labelled hypothesis; citations checked; reproducible evaluation set.

## Phase 6 — Execution and automation
Deliverables: action proposals, governance policies, approval UX, initial safe adapters, durable schedules/workflows, audit.
Exit: approval required for high-risk actions; revoke/cancel behavior verified; replay/idempotency tests; no generic shell by default.

## Phase 7 — Interface and packaging
Deliverables: React UX, responsive PWA, Tauri integration, offline read-only mode, installers, backup/restore and diagnostics.
Exit: supported platform packaging tests, origin/auth protections, keyboard workflows, recovery drill.

## Milestone gates
Every phase requires PRD traceability, unit/API/integration tests, security/privacy review, migration/recovery evidence, updated docs and architect approval.

## Current status
Phase 0 governance and repository baseline are complete as a draft. Phase 1 implementation evidence is complete for the defined Core Platform scope: Core API, request correlation and JSON logs, liveness/readiness, SQLite/Alembic with disposable round-trip verification, OpenAPI snapshot, full backend CI, and React scaffold. Formal Phase 1 closure awaits founder/architect acceptance. Phase 2 has started with the local browser boundary (ADR-0006), explicit identity/profile/preferences/consent (ADR-0007), and local Ollama adapter. The initial chat UI and persisted idempotent turn retries are integrated (ADR-0009), including content-bound keys, duplicate replay, active-turn leases and failure recovery. The first user-controlled Memory Engine slice is implemented (ADR-0010): consent-gated proposals, explicit approval, provenance, lexical retrieval and content purge. User-managed agent memory grants and internal read/proposal authorization gates are implemented (ADR-0011); explicit per-workflow memory-context request and trusted task-bound agent authorization are implemented (ADR-0012); agent-grant management UI is implemented; agent-originated memory proposal persistence with mandatory user approval (ADR-0013) is implemented; agent-originated action proposal intake is now wired behind explicit workflow opt-in, agent adapter allowlists and active capability grants (ADR-0016), with no agent approval or execution path; durable Governance API, capability grants, digest-bound approvals and immutable audit records (ADR-0014) are implemented; explicit execution API, canonical approved-workspace registry, execution replay and workspace management UI (ADR-0015) are implemented; Knowledge Engine v1 local-private sources, text ingestion, deterministic chunks, FTS5 retrieval, evidence-linked claims and explicit verification (ADR-0017) are implemented; PDF/Office parsing, web connectors, semantic retrieval, agent knowledge grants, retention automation, conflict resolution and prompt-injection policy tests remain outstanding. Phase 2 and later are not production-complete.
