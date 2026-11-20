# Integration Contracts — SPARKLE Gen 4

- **Document ID:** SPK-CONTRACT-001
- **Version:** 0.1.0
- **Status:** Proposed

## 1. Contract principles

All cross-module interfaces are explicit, typed and versioned. Modules own their data and migrations. A caller uses an application-service contract or domain event; it must not query another module's tables. Network and worker boundaries validate schemas at runtime.

## 2. Common envelope

Every command carries:
- `contract_version` (semver string)
- `request_id` (UUID)
- `correlation_id` (UUID)
- `requested_at` (UTC timestamp)
- `actor` (user, system, worker identity)
- `idempotency_key` where operation may be retried

Every result carries:
- `contract_version`
- `request_id`
- `status` (success, rejected, retryable_failure, permanent_failure)
- typed `data` or machine-readable `error`

Never use free-form model output as a command payload without parsing and schema validation.

## 3. Core interfaces

### Task submission
`POST /api/v1/tasks`

Request fields: `task_type`, `goal`, optional `context_refs[]`, `priority`, `deadline_at`, `budget`, `requested_capabilities[]`, `idempotency_key`.

Response: `task_id`, `status=queued`, `created_at`, `status_url`.

### Task status
`GET /api/v1/tasks/{task_id}`

Response: task identity, state, progress summary, timestamps, current step, approval blockers, failure code if present. Never expose secrets or hidden chain-of-thought.

### Approval
`POST /api/v1/governance/proposals/{proposal_id}/decision`

Request: `decision` (approve/reject), `proposal_digest`, optional `reason`. Requires authenticated user actor and fresh authorization. Approval cannot alter the action payload; changed proposal requires new approval.

### Memory
`POST /api/v1/memories`, `GET /api/v1/memories`, `PATCH /api/v1/memories/{id}`, `DELETE /api/v1/memories/{id}`

Write schema must include kind, content, provenance, sensitivity, confidence where applicable, and user-review status. Reads apply access and sensitivity filters. Deletion must include derived-data invalidation policy.

### Knowledge source
`POST /api/v1/knowledge/sources`, `GET /api/v1/knowledge/sources/{id}`

A source record has stable ID, source type, locator, content hash, retrieved time, permissions and provenance. Derived chunks and claims reference the source.

### Proposed action
An agent may emit an `ActionProposal`, never an executable shell command. Required fields: action type, adapter name, typed parameters, risk class, rationale summary, expected side effects, reversibility, idempotency key and evidence references. Governance returns a decision and, where needed, an approval request. Execution adapter receives only an approved and digest-matched proposal.


### Local browser session and identity

- `GET /api/v1/session` bootstraps an ephemeral process-local bearer token for a configured browser Origin or same-origin Referer. The token is held in browser memory and rotates with the API process.
- Private `/api/v1` reads and writes require the bearer token. Mutations additionally require an allowlisted Origin. `/health` and `/ready` remain public read-only probes. This is a local CSRF boundary, not remote-user authentication.
- `GET /api/v1/identity/profile` returns the explicitly created local profile; `POST` creates it once; `PATCH` requires `expected_version` and uses compare-and-update.
- `POST /api/v1/identity/preferences` requires `confirmed_by_user=true`, a sensitivity label and a bounded JSON value. `DELETE /api/v1/identity/preferences/{key}` removes a preference.
- `POST /api/v1/identity/consents` appends a `granted`, `denied` or `revoked` decision scoped by purpose and resource. No record means not allowed; the latest unexpired decision wins.
- Identity is not inferred from model output. The local single-user identity is `local`; remote/multi-user identity is out of scope.


### Conversations and local inference

- `POST /api/v1/conversations` creates a conversation for the explicit local profile.
- `GET /api/v1/conversations` lists the local user's conversations; `GET /api/v1/conversations/{id}` returns visible messages only.
- `POST /api/v1/conversations/{id}/messages` requires `Idempotency-Key` (8–128 characters) and `local_model_processing` consent scoped to `ollama`. The key is scoped to the conversation and bound to a SHA-256 content hash.
- Repeated completed submissions replay the original result (`replayed=true`) without another inference call. A key reused with different content returns 409. Active leases return 409 with `Retry-After`; failed/expired turns can be reclaimed with the same key.
- Assistant messages are marked `output_trust=untrusted`. Provider failures return a 502 machine-readable error; no synthetic assistant response is stored. The user message remains persisted for retry.
- `DELETE /api/v1/conversations/{id}` deletes the conversation and its messages. Hidden reasoning is never persisted.


### User-controlled memory

- POST /api/v1/memory/proposals requires a local profile and affirmative memory_persistence consent scoped to local. User statements or user-selected assistant-message excerpts are persisted as proposed, with version and origin provenance. Conversation sources must resolve to an assistant message in the local user's conversation; they are never saved automatically.
- GET /api/v1/memory/proposals returns pending user-review items. POST /api/v1/memory/{id}/approve re-checks consent and promotes the item to active; POST .../reject rejects it.
- GET /api/v1/memory returns the user's active records; GET /api/v1/memory/search?q=... searches only active, non-expired FTS5 records. Proposed memories never enter retrieval.
- GET /api/v1/memory/{id} exposes the user's record and provenance. DELETE /api/v1/memory/{id} purges content, provenance excerpts, embeddings and FTS index entries while retaining a content-free tombstone and audit/outbox metadata.
- Consent revocation blocks new proposals and approvals but does not block listing, reading, rejecting or deleting existing user data.
- POST /api/v1/memory/agent-grants creates a user-managed grant for a registered agent. GET lists grants; DELETE revokes one. A grant specifies scope, category allowlist, maximum sensitivity, read/propose capabilities and optional expiry. Creation requires memory consent; listing and revocation remain available after consent revocation.
- TaskSubmission may include optional memory_access {scope, query, limit} and memory_proposals {scope, max_proposals}. Both are absent by default. Orchestration uses the agent ID on the persisted, registry-validated task row, checks the matching grant and local memory consent, and attaches only database-filtered active/approved/unexpired records as authorized_memory_context. User context cannot set this reserved field.
- Agent memory reads produce content-free per-record audit entries. Missing/insufficient grants fail the task closed and are not retried. Reusing a workflow idempotency key with different context or memory_access is rejected.
- When memory_proposals is explicitly requested, agents may return a bounded strict memory_proposals array. Orchestration validates it, rechecks grants, and persists the batch atomically as proposed with agent/task provenance and deterministic task/index IDs. User approval remains mandatory before retrieval. Proposal output is stripped from downstream task payloads after processing; interrupted persistence is recovered idempotently. There is no public endpoint where a caller can impersonate an agent to retrieve or propose memory.

## 5. Durable worker contract

Worker envelope contains task ID, lease ID, lease expiry, attempt number, agent ID/version, typed input reference, permitted capabilities, execution budget and correlation ID. Workers heartbeat and may complete only while holding a valid lease. Results are typed, size-bounded and persisted before acknowledgement. At-least-once delivery requires idempotent handlers.

## 5. Domain events

Events are immutable facts, not commands. Initial examples: `TaskQueued`, `TaskStarted`, `TaskProgressed`, `TaskCompleted`, `TaskFailed`, `ApprovalRequested`, `ApprovalGranted`, `ApprovalRejected`, `MemoryCreated`, `MemoryDeleted`, `SourceIngested`, `ActionExecuted`.

Event envelope: event ID, event type, schema version, aggregate ID, occurred-at, correlation ID, actor ID and minimal payload. Persist outbox records in the same transaction as the domain change before publishing to in-process/worker consumers.

## 6. Contract compatibility

- Adding optional fields is generally backward-compatible.
- Removing/renaming fields, changing semantics or tightening validation is breaking.
- Consumers ignore unknown optional fields but reject unsupported major contract versions.
- Every contract change includes consumer tests and compatibility notes.
- Contract fixtures live under `contracts/fixtures/` and are tested in CI.

### Governance API
- GET /api/v1/governance/catalog returns only registered agents and enabled adapter contracts.
- POST /api/v1/governance/proposals accepts a strict action request; the API derives user:local actor identity. Idempotency is scoped to actor and key and content-bound.
- GET /api/v1/governance/proposals and GET /api/v1/governance/proposals/{proposal_id} return proposal status, digest and approval metadata.
- POST /api/v1/governance/proposals/{proposal_id}/decision records explicit user approval or rejection. Approvals expire after at most 15 minutes and are bound to the proposal ID and immutable digest. All medium-, high- and critical-risk actions require approval, even if an adapter does not request it explicitly.
- DELETE /api/v1/governance/approvals/{approval_id} revokes approval and returns an unexecuted proposal to pending review.
- GET|POST /api/v1/governance/capability-grants and DELETE /api/v1/governance/capability-grants/{grant_id} manage expiring/revocable grants for registered agents only. Capabilities must be declared by an enabled adapter. The agent manifest's allowed_tools list is an additional independent restriction; a capability grant alone never expands the tool allowlist.
- GET /api/v1/governance/audit returns content-free governance audit metadata. SQLite triggers reject audit updates and deletes.
- POST /api/v1/governance/workspaces registers an existing local directory after explicit user confirmation; GET lists roots; DELETE disables a root. System roots and sensitive components are rejected, roots are canonicalized, and runtime access fails closed if the path changes or disappears.
- POST /api/v1/execution/proposals/{proposal_id}/execute requires confirmed_by_user=true. The API loads the current persisted proposal and approval, refreshes active workspace roots, and invokes ExecutionEngine. The engine re-evaluates durable policy immediately before execution. Approval is not execution: a separate explicit execution request is required.
- Successful execution marks the proposal executed and writes content-free governance audit metadata. A repeated request replays the durable execution journal result; it does not repeat the action. No generic shell endpoint is exposed.


## Agent action proposal intake (ADR-0016)

An action proposal can be emitted by an agent only when the workflow explicitly supplies `action_proposals` with a user-selected `workspace_id` and `max_proposals` (1–3). Agent output is limited to `action_type`, `adapter`, `parameters`, and `rationale_summary`; identity, workspace, idempotency key, effect metadata, approval, and execution confirmation are server-derived or separately user-controlled. The persisted task agent ID is authoritative. The adapter must be in that agent's `allowed_tools`, and all adapter capabilities must have active grants. Adapter input schema validation runs before persistence. Deterministic task/index idempotency keys make retries safe. The response exposes proposal IDs only; raw model proposals are removed from task output. User approval and a separate execution confirmation remain mandatory where policy requires them. Empty agent allowlists remain the default.


### Knowledge Engine v1

- `POST /api/v1/knowledge/sources` registers local-private source metadata. `locator` is descriptive only and is never fetched.
- `POST /api/v1/knowledge/sources/{source_id}/documents` accepts user-confirmed UTF-8 text up to the configured byte limit, stores a SHA-256 hash, and creates deterministic overlapping chunks with document offsets. Same-source/same-content retries return the existing document.
- `GET /api/v1/knowledge/search?q=...` uses tokenized, quoted FTS5 terms; callers may bound maximum sensitivity. Results preserve source/document IDs and chunk offsets.
- `POST /api/v1/knowledge/claims` requires evidence links to active chunks. Evidence offsets are relative to the chunk and relation is `supports`, `contradicts`, or `context`. Claims always begin `unverified`.
- `POST /api/v1/knowledge/claims/{id}/verify` requires explicit local-user confirmation and at least one supporting evidence link.
- `DELETE /api/v1/knowledge/sources/{id}` requires explicit confirmation and purges derived document/chunk/FTS content and evidence links. Unsupported claims are removed; verified claims without remaining support become unverified.
- All knowledge writes require an active `knowledge_persistence` consent for local scope. Reads and deletion require the explicit local profile but remain possible after consent revocation.
