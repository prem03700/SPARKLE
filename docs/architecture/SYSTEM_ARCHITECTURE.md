# SPARKLE Gen 4 — System Architecture

- **Document ID:** SPK-ARCH-001
- **Version:** 0.1.0
- **Status:** Proposed baseline

## 1. Architecture decision

Use a **modular monolith** for domain and application services, with **isolated worker processes** for durable jobs and untrusted/long-running agent work. Keep deployment local-first. Do not introduce distributed services until measurable scaling, fault isolation or deployment constraints justify the complexity and an ADR approves it.

## 2. Context and trust boundaries

```text
 [User]
   | trusted interactive intent / approval
   v
 [React UI] <----> [Tauri shell / PWA]
   | versioned HTTP API
   v
+---------------- SPARKLE local host ----------------+
| [FastAPI application / Core]                        |
|   | module interfaces                               |
|   +-- Identity  Memory  Knowledge  Intelligence     |
|   +-- Orchestration  Governance  Execution          |
|   +-- Automation                                    |
|   |                                                 |
|   +-- [SQLite: domain state + durable task queue]   |
|   |                                                 |
|   +-- [Worker supervisor] -- IPC/DB leases ---------+---+
+-----------------------------------------------------+   |
                                                          v
                                                [Isolated worker processes]
                                                          |
                                          bounded model/tool adapters
                                              |           |
                                          [Ollama]   [approved connectors]
```

Trust zones:
1. User interface: untrusted input; no direct database or privileged OS access.
2. API/application: authenticated local boundary, policy enforcement and validation.
3. Domain persistence: local data; migrations and backup discipline.
4. Worker runtime: separate process, least privilege, bounded resources and tools.
5. Model/retrieved content: untrusted probabilistic output and external data.
6. Execution adapters: high-risk capability boundary requiring governance.

## 3. Module responsibilities and dependencies

| Module | Owns | May depend on | Must not do |
|---|---|---|---|
| SPARKLE Core | lifecycle, config, DI, logging, health, module registry | shared primitives | own all domain logic |
| Personal Identity | explicit profile, preferences, consent context | Core, Governance interfaces | silently infer/overwrite identity |
| Orchestration | durable tasks, plans, dependency graph, dispatch | Core, Governance, Agent contracts | run arbitrary tools directly |
| Agent Runtime | worker lifecycle, agent protocol, budgets, tool sandbox interface | Core contracts, Intelligence interface | bypass policy or persist domain records directly |
| Memory | episodic and durable memories, lifecycle, retrieval | Core, Identity policy | treat model output as verified fact |
| Knowledge | sources, documents, chunks, claims, provenance | Core, Intelligence embeddings interface | discard source lineage |
| Intelligence | model providers, prompt templates, structured output, evaluations | Core | own user memory or execute actions |
| Execution | action proposals, adapters, result capture | Governance interface, Core | approve itself or run unbounded shell |
| Governance | durable action proposals, risk policy, agent capability grants, digest-bound approvals, revocation and audit | Core, Identity policy context, registered adapter contracts | delegate policy decisions to model or let agents self-approve |
| Automation | schedules, triggers, workflow state | Orchestration, Governance | bypass approvals |
| Interface | HTTP schemas, UI composition, API versioning | application services | contain domain rules or access DB directly |

Dependency direction: UI/API -> application use cases -> domain interfaces; adapters implement interfaces. Avoid circular imports. Cross-module calls use public application contracts or domain events, not another module's private tables.

## 4. Runtime and process model

- One API process (FastAPI/Uvicorn).
- One supervisor process to claim durable work and dispatch isolated worker processes.
- Worker processes claim task leases and heartbeat; worker count and resource budget are configurable.
- Ollama is an external local process accessed through a provider adapter.
- UI runs as browser/PWA or packaged Tauri webview.
- API binds to 127.0.0.1 by default. Non-loopback mode requires a documented security configuration.

The durable queue is stored in SQLite for initial single-host operation. Claiming uses a transaction and lease token; a worker must prove lease ownership before state mutation. Expired leases are reclaimed according to bounded retry rules. Long-running inference renews heartbeat. At-least-once delivery is assumed; handlers must be idempotent. Exactly-once execution is not promised.

## 5. Data architecture

SQLite is owned behind repository interfaces. Use explicit schema migrations. Store timestamps as UTC ISO-8601 or integer epoch consistently (choose and document in initial migration). UUID identifiers are preferred for domain records. Use foreign keys, WAL where appropriate, busy timeout, and transactional writes. Backups must use SQLite's backup API or a safe checkpoint-aware procedure, not blind copying of a live database.

Initial bounded contexts:
- identity: profiles, preferences, consent records
- tasks: task, task_events, task_dependencies, worker_leases
- agents: agent_definitions, agent_versions, agent_runs, tool_invocations
- memory: memory_items, memory_links
- knowledge: sources, documents, chunks, claims, evidence_links
- governance: policies, approval_requests, approval_decisions, audit_events
- execution: action_proposals, action_runs
- automation: schedules, workflow_definitions, workflow_runs

Knowledge v1 stores only user-supplied UTF-8 text. Sources are local-private and sensitivity-labelled; documents are SHA-256 content-hashed and chunked with stable source offsets. SQLite FTS5 is derived and rebuilt from active chunks. Claims are distinct from source text and cannot be verified without a supporting evidence link and explicit user confirmation. Source deletion purges derived text/indexes and removes or downgrades unsupported claims. Knowledge writes require dedicated revocable consent. Source locators are never fetched.

Do not create all tables speculatively. Introduce each with its owning module and migration when its milestone is scheduled.

## 6. API conventions

- Prefix: `/api/v1`.
- JSON request/response; UTF-8.
- Pydantic schemas at the boundary.
- Error envelope: `{ "error": { "code": "...", "message": "...", "request_id": "...", "details": {} } }`.
- Stable machine-readable error codes.
- Pagination is cursor-based for collections expected to grow.
- Idempotency key for retryable create/execute operations.
- OpenAPI is generated and versioned with release artifacts.
- Breaking changes require a new API version or explicit compatibility plan.

## 7. Security architecture

- Loopback-only by default; local private API routes require an ephemeral per-process bearer session.
- Browser mutations require an exact allowlisted Origin; private reads require the bearer token; CORS is strict and non-loopback clients are rejected.
- The local session is a CSRF boundary for a single OS user, not remote or multi-user authentication. Remote exposure requires a separate auth design and ADR.
- No wildcard CORS.
- Explicit capability tokens for worker tools; short-lived and scoped to a task.
- Default deny for execution. Risk is derived from registered adapter side effects; medium/high/critical actions require approval. A separate explicit user execution request is required after approval.
- Filesystem adapters receive only canonical user-approved workspace roots; disabled roots, system roots, protected components and root-symlink redirection fail closed. Successful execution results are replayed from the durable journal instead of repeating side effects. Approval is external to the model, user-only, expiring/revocable and bound to proposal ID plus immutable action digest.
- Agent authorization requires both an expiring/revocable capability grant and a registered manifest tool allowlist. User identity is derived from the local browser session, never request payloads.
- Governance audit records contain content-free metadata and are append-only at the SQLite boundary. The ExecutionEngine GovernancePort rechecks persisted policy immediately before execution.
- No generic shell tool in the default tool registry.
- Documents, tool outputs and model responses are treated as data, never policy instructions.
- Audit events redact sensitive payloads and include actor, correlation ID, policy result and action digest.
- Secrets are not committed and are not logged.

## 8. Observability

Every request and task gets a correlation ID. Record structured logs, task state transitions, model provider/model ID, duration, retries, adapter outcome and policy decisions. Logs must be useful without dumping raw personal content. Health endpoints distinguish liveness from readiness and check configured local dependencies without performing expensive model inference.

## 9. Failure and recovery

- API restart: durable tasks remain persisted.
- Worker crash: lease expires; safe retry policy applies.
- Ollama down: inference task enters retryable dependency failure; no fake response.
- SQLite busy/locked: bounded retry with backoff; no silent dropped write.
- Invalid model output: schema validation failure, trace retained, no downstream execution.
- Approval timeout/revocation: action remains unexecuted.
- Adapter version or proposal digest mismatch: deny execution and require a new proposal/review.
- Partial workflow failure: preserve completed steps and compensation state; do not automatically rerun irreversible steps.

## 10. Deployment profiles

- Development: API + frontend dev server + local SQLite + Ollama.
- Desktop: Tauri shell + local API/worker supervisor + local SQLite + Ollama dependency or user-managed service.
- PWA: responsive browser client. Offline read-only cache initially; mutation queue only after conflict and security semantics are designed.
- Cloud/private deployment is outside initial scope and requires a separate threat model and ADR.

## 11. Evolution criteria

Consider splitting a module or service only when at least one is evidenced: independent scaling requirement, distinct security boundary, resource isolation requirement, release cadence conflict, or operational fault domain. Record measured evidence, complexity cost and migration path in an ADR.
