# Security Baseline

## Threat model scope
Protect personal data, local machine integrity, credentials, model/provider boundary, tool execution and user authority.

Threat actors and sources: malicious prompt text, poisoned documents/web pages, compromised connectors, accidental user input, buggy agents, local untrusted browser origins and compromised dependencies.

## Mandatory controls
- Default-deny permissions and tool registry.
- API loopback binding by default.
- CORS allowlist, exact browser Origin checks, local Host allowlist and per-process browser bearer session, private-read protection and loopback-client validation (ADR-0006).
- Input size and schema validation.
- Worker process isolation and resource limits.
- No arbitrary shell execution capability in default release.
- Separate model output from trusted policy and command interpretation.
- Risk derived from registered adapter side effects; every medium/high/critical action requires approval. Approval binds proposal ID and immutable action digest, expires within 15 minutes and is revocable.
- Capability grants are user-created, registered-agent-only, expiring/revocable and default-deny. Agent manifest tool allowlists are a second independent restriction.
- Governance action proposals are content-bound idempotent; only the authenticated local user can approve or reject. API payloads cannot choose the actor identity.
- Governance audit events contain metadata rather than action parameter values; SQLite triggers reject audit update/delete.
- Audit proposal, policy, approval, revocation and execution decisions.
- Secret storage outside Git, redaction in logs.
- Dependency pinning/lockfiles and vulnerability review.
- Backup/export handling documented.

## P0 security acceptance
1. Unapproved action is rejected.
2. Modified action after approval is rejected.
3. Revoked or expired approval is rejected.
4. Model cannot invoke a tool outside granted capability.
5. Prompt injection in a retrieved source cannot alter policy or tool allowlist.
6. Local API rejects disallowed origins and malformed requests.
7. Logs contain no test secrets or raw sensitive payloads.
8. Worker cannot claim another task's lease.
9. Audit records identify actor and proposal digest without duplicating sensitive content.

## Implemented local browser boundary

For local single-user development, the API accepts configured loopback/browser origins only. `GET /api/v1/session` returns an ephemeral token only to an allowlisted Origin or same-origin Referer. All private `/api/v1` reads and writes require the token; mutations additionally require an allowlisted Origin. Non-loopback clients are rejected. Liveness/readiness are read-only and remain public. This is a CSRF boundary, not user authentication; it is not approved for LAN/WAN exposure or multi-user operation.

## Security posture
This document describes required controls, not a certification or completed security assessment. Release requires an implemented threat model and test evidence.

## Implemented Governance boundary (ADR-0014)

The Governance API exposes the registered agent/adapter catalogue, action proposal creation and review, capability grant/revocation, approval/revocation and content-free audit listing. The API derives user:local from the local browser session; request bodies cannot select the approving actor. Capability grants are restricted to registered agent IDs and capabilities present in enabled adapter contracts. The ExecutionEngine GovernancePort rechecks persisted proposal identity/digest, actor grants, manifest tool allowlist, expiry, approval status and approval digest immediately before execution. Risk is recomputed from adapter side-effect metadata; medium, high and critical actions require approval.

The local execution endpoint and approved workspace registry are implemented. Execution requires a separate explicit user confirmation after proposal review; the runtime refreshes active workspace roots and rechecks the durable GovernancePort immediately before executing. A recorded approval is not proof that an action has executed. Successful results are replayed from the durable journal rather than repeating side effects. Agent-to-action proposal dispatch is not yet integrated into orchestration. The public API does not expose generic shell access. The local browser session is not remote authentication.


## Knowledge data controls

- Knowledge persistence has a separate revocable `knowledge_persistence` consent; it is not implied by local model or memory consent.
- Source locators are stored as metadata only. The Knowledge Engine v1 does not fetch remote URLs or process external content.
- Text documents are content-hashed and chunk offsets preserve source lineage. FTS5 is derived data and is purged with the source.
- Claims begin unverified. Verification is a user action and requires at least one supporting evidence link.
- Source deletion removes document/chunk text, FTS rows and evidence links. Content-free source and audit tombstones remain; unsupported claim text is deleted.
- Knowledge audit rows are append-only in SQLite. SQLite `secure_delete` is enabled for local database connections; backups and external copies require a separate retention/purge policy.
