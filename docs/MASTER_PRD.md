# SPARKLE Gen 4 — Master Product Requirements Document

- **Document ID:** SPK-PRD-001
- **Status:** Baseline draft — architecture owner approval required for scope changes
- **Version:** 0.1.0
- **Date:** 2026-11-16
- **Product owner:** Founder / Chief Software Architect
- **Classification:** Internal

## 1. Product definition

SPARKLE (Strategic Personal AI for Research, Knowledge, Learning and Execution) is a personal AI operating ecosystem designed to coordinate specialized agents around a persistent, user-controlled personal context. It supports research, knowledge organization, learning workflows, planning, and authorized execution through a local-first interface.

SPARKLE is not merely a chatbot, prompt collection, autonomous shell agent, or thin wrapper around a single model. Its differentiating product value is governed continuity: the ability to preserve context with provenance, coordinate bounded specialist work, produce inspectable results, and execute only within explicit authority.

## 2. Product vision and outcomes

### Vision
A dependable personal intelligence and execution environment that helps one person reason, learn, research, plan and complete work across time.

### Product outcomes
1. Persistent personal context that the user can inspect, correct, export and delete.
2. Reliable multi-agent work with explicit task ownership, bounded tools, budgets and deadlines.
3. Research outputs with source provenance, claim-level evidence and uncertainty.
4. Durable, resumable workflows that survive process restarts.
5. Safe execution of authorized operations with approvals, audit records and rollback where possible.
6. A consistent desktop and mobile-web experience over versioned APIs.

### Non-goals for initial release
- Training a foundation model.
- Replacing the operating system or unrestricted control of the host.
- Fully autonomous financial, legal, medical, identity, account or destructive actions.
- Public multi-tenant SaaS, team collaboration, or cloud synchronization.
- Distributed microservices, Kubernetes, or a mandatory external cloud dependency.
- Treating model output as verified fact or an approval.
- Copying Gen 3 implementation code or carrying its architecture forward by default.

## 3. Target user and operating assumptions

Initial user: one technically capable individual operating SPARKLE on a personal Linux workstation. The architecture should not hard-code single-user assumptions into every domain entity, but multi-user isolation is not an initial release commitment.

Primary deployment: local machine. Inference: local Ollama endpoint. Persistence: local SQLite. Internet access is optional and must be explicit per connector or research operation.

## 4. Product principles

- Local-first, privacy-preserving, user-owned data.
- Human authority over consequential operations.
- Evidence before confidence; provenance before memory promotion.
- Deterministic state transitions around probabilistic model calls.
- Small, composable modules and stable contracts.
- Observable, debuggable, testable behavior.
- Graceful degradation when a model or external service is unavailable.
- No fabricated tool success, citations, test results or implementation status.

## 5. Functional requirements

Priorities: **P0** release-blocking; **P1** important follow-up; **P2** later.

### 5.1 SPARKLE Core
- **CORE-001 P0:** Expose application health, version and capability metadata.
- **CORE-002 P0:** Load validated configuration with safe defaults and secret redaction.
- **CORE-003 P0:** Provide structured logging, correlation IDs and error envelopes.
- **CORE-004 P0:** Register internal modules through explicit interfaces; prevent hidden cross-module database coupling.
- **CORE-005 P1:** Support feature flags with auditable configuration.

### 5.2 Personal Identity Engine
- **ID-001 P0:** Maintain an explicit user profile and preferences separate from inferred facts.
- **ID-002 P0:** Store each personal fact with source, confidence, timestamps, sensitivity class and lifecycle state.
- **ID-003 P0:** Let the user inspect, correct, export and delete personal facts.
- **ID-004 P0:** Require consent and policy checks before sensitive context is sent to a model or connector.
- **ID-005 P1:** Support time-bounded preferences and conflict resolution.

### 5.3 Agent Orchestration Engine
- **ORCH-001 P0:** Accept typed task requests and create durable task records.
- **ORCH-002 P0:** Build a bounded execution plan with inputs, outputs, dependencies, deadline and resource budget.
- **ORCH-003 P0:** Track task state, retries, cancellation, timeout and partial failure.
- **ORCH-004 P0:** Enforce agent/tool permissions and maximum parallelism.
- **ORCH-005 P1:** Support dependency graphs, delegation and resumable workflows.

### 5.4 Agent Runtime
- **AGENT-001 P0:** Run agents in isolated worker processes with typed input/output schemas.
- **AGENT-002 P0:** Enforce tool allowlists, timeouts, output limits and execution budgets.
- **AGENT-003 P0:** Record model, prompt-template version, tool calls and outcome metadata.
- **AGENT-004 P0:** Treat model responses and retrieved content as untrusted data.
- **AGENT-005 P1:** Support pluggable agent definitions and versioned capabilities.

### 5.5 Memory Engine
- **MEM-001 P0:** Store episodic events and user-approved durable memories separately.
- **MEM-002 P0:** Preserve provenance, confidence, created/updated/expiry times and deletion status.
- **MEM-003 P0:** Support retrieval with relevance, recency and access filtering.
- **MEM-004 P0:** Never promote a model inference to a user fact without a defined policy and user visibility.
- **MEM-005 P1:** Support deduplication, contradiction detection and memory compaction.

### 5.6 Knowledge Engine
- **KNOW-001 P0:** Manage documents, notes, sources and extracted knowledge as distinct records.
- **KNOW-002 P0:** Preserve source identity, location, retrieval time, content hash and access restrictions.
- **KNOW-003 P0:** Support keyword and metadata retrieval initially; semantic indexing is P1.
- **KNOW-004 P0:** Link claims and generated outputs to evidence records.
- **KNOW-005 P1:** Add local embeddings and hybrid retrieval behind an interface.

### 5.7 Intelligence Engine
- **INT-001 P0:** Provide a model-provider abstraction with Ollama as the initial local provider.
- **INT-002 P0:** Validate structured model outputs against schemas.
- **INT-003 P0:** Record model identifier, parameters, prompt version, latency and token/size metrics when available.
- **INT-004 P0:** Distinguish generated hypotheses from verified findings.
- **INT-005 P1:** Support model routing, evaluation suites and fallback policy.

### 5.8 Execution Engine
- **EXEC-001 P0:** Represent every operation as a typed action proposal before execution.
- **EXEC-002 P0:** Classify actions by risk and authority requirement.
- **EXEC-003 P0:** Require explicit approval for consequential, external, destructive or irreversible actions.
- **EXEC-004 P0:** Execute through least-privilege adapters with bounded arguments and timeout.
- **EXEC-005 P0:** Record approval, actor, parameters, outcome and evidence in an append-only audit trail.
- **EXEC-006 P0:** Support dry-run and idempotency for eligible operations.
- **EXEC-007 P1:** Add rollback/compensation handlers where semantically possible.

### 5.9 Governance Engine
- **GOV-001 P0:** Maintain policy decisions for data access, model calls, tools and execution.
- **GOV-002 P0:** Deny by default when required policy or permission information is missing.
- **GOV-003 P0:** Apply sensitivity labels and outbound-data controls.
- **GOV-004 P0:** Provide an inspectable audit history.
- **GOV-005 P0:** Support user pause, cancel and revoke controls.
- **GOV-006 P1:** Add policy simulation and configurable risk profiles.

### 5.10 Automation Engine
- **AUTO-001 P0:** Persist schedules/triggers and workflow state.
- **AUTO-002 P0:** Prevent duplicate triggering through idempotency keys and execution leases.
- **AUTO-003 P0:** Support pause, resume, cancellation and missed-run policy.
- **AUTO-004 P0:** Require explicit approval when a workflow contains approval-gated operations.
- **AUTO-005 P1:** Support event-driven triggers and human-in-the-loop checkpoints.

### 5.11 Interface Layer
- **UI-001 P0:** Provide a React/TypeScript interface for chat, task status, approvals and audit inspection.
- **UI-002 P0:** Clearly distinguish proposed, running, completed, failed and approval-required states.
- **UI-003 P0:** Provide user controls for memory inspection and deletion.
- **UI-004 P0:** Expose system health and model connectivity status.
- **UI-005 P1:** Support responsive PWA installation and offline read-only access.
- **UI-006 P1:** Integrate a Tauri desktop shell with narrow, permission-gated native capabilities.

## 6. Quality attributes and measurable targets

Targets below are initial engineering objectives, to be validated on declared reference hardware before release. They are not current performance claims.

| Attribute | Initial target |
|---|---|
| Local availability | Clean startup and health check without network access |
| API latency | p95 under 300 ms for local non-inference read endpoints at 1 user / 10 concurrent API requests |
| Task durability | Accepted task survives process restart; no silent loss |
| Auditability | 100% of execution attempts have an audit record |
| Authorization | 100% of policy-denied execution tests are blocked |
| Data integrity | Migration, rollback strategy and backup/restore tests pass |
| Reliability | No unhandled exception in P0 acceptance suite |
| Accessibility | Keyboard-operable core workflows; semantic controls |
| Privacy | No secrets or unapproved sensitive data in logs |
| Testability | Unit, API, integration and security regression suites in CI |

## 7. System constraints

- Backend: Python + FastAPI.
- Frontend: React + TypeScript.
- Desktop: Tauri.
- Mobile initial delivery: responsive PWA.
- Database: SQLite with explicit migrations.
- Inference: Ollama local provider; provider interface must avoid Ollama-specific leakage into domain modules.
- Task processing: durable database-backed queue and isolated workers initially. Use leases, heartbeats and idempotency; do not use in-memory background tasks as the system of record.
- Architecture: modular monolith; separate processes for workers where isolation or long-running inference requires it.

## 8. Security and privacy requirements

- Threat model covers prompt injection, malicious documents, tool abuse, privilege escalation, local API exposure, secret leakage, data corruption and unsafe automation.
- Bind local services to loopback by default; require explicit configuration and authentication for non-loopback access.
- Use allowlisted tools, schema-validated arguments and capability-scoped credentials.
- Treat retrieved documents and model output as untrusted.
- Never allow a model to grant itself permissions or approve its own action.
- Approval tokens are scoped, expiring, single-use where practicable, and bound to the proposed action digest.
- Store secrets outside source control and redact them in logs.
- Encrypt sensitive exports and backups where practical; document SQLite-at-rest limitations for the initial local deployment.
- Maintain a data retention, export, deletion and recovery policy.

## 9. Data ownership and retention

The user owns personal profile, memory, knowledge, task and audit data. Data records must have stable IDs and provenance. Deletion semantics must be defined for source documents, derived embeddings, cached summaries and backups. Audit records that cannot be altered must not be used to retain deleted sensitive content; store minimal event metadata and references, not unnecessary payload copies.

## 10. Interfaces and integrations

- Local Ollama HTTP API behind Intelligence provider adapter.
- Optional external web/research connectors behind Knowledge connector interface, disabled until configured.
- Frontend communicates only through versioned backend API.
- Tauri native functions communicate through narrowly scoped command contracts; no generic arbitrary shell command bridge.
- PWA uses the same API and may offer limited offline functionality. Local backend reachability on mobile is a separately assessed deployment concern.

## 11. Release strategy

- **R0 Foundation:** architecture, repository, build/test pipeline, API skeleton, database migration baseline, health checks.
- **R1 Governed Personal Assistant:** identity/profile, conversation/task persistence, local model adapter, explicit approval workflow, audit.
- **R2 Persistent Intelligence:** memory lifecycle, knowledge sources, provenance-aware retrieval.
- **R3 Research & Specialist Agents:** durable orchestration, agent worker isolation, research pipelines and evidence.
- **R4 Controlled Execution & Automation:** approved action adapters, schedules, recovery and observability.
- **R5 Cross-device experience:** PWA hardening, Tauri desktop integration, packaging and backup/restore.

## 12. Acceptance and change control

A requirement is accepted only when:
1. Acceptance criteria are mapped to automated tests or an explicit justified manual test.
2. Module contract and error behavior are documented.
3. Security and privacy implications are reviewed.
4. Integration tests pass against real module boundaries.
5. Failure, restart, cancellation and recovery behavior are verified where applicable.
6. Documentation and migration notes are updated.
7. Architecture owner approves the deliverable.

Scope changes require PRD revision and impact analysis. Architectural changes require ADR approval before implementation.

## 13. Open decisions

- Exact auth boundary for local desktop/PWA and loopback API.
- Worker transport and lease recovery implementation details.
- Encryption/key management for local sensitive data.
- Search indexing strategy and local embedding model.
- Reference hardware and supported Ollama model matrix.
- Mobile PWA connectivity model to local host.
- Whether Tauri packages and manages backend lifecycle or connects to a separately managed local service.

These remain open until evidence and ADRs resolve them.
