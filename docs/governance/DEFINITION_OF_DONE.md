# Definition of Done and Engineering Governance

## Work item completion
A deliverable is not complete until:
1. Requirement IDs and scope are identified.
2. Implementation is inside the owning module.
3. Public contract, error cases and permission requirements are documented.
4. Unit tests cover normal, edge and failure behavior.
5. API/integration tests exercise the real module boundary.
6. Security, privacy and prompt-injection risks are assessed where relevant.
7. Migration is reversible or has a documented forward-recovery strategy.
8. Static checks, formatting and type checks pass.
9. Logs and metrics are useful and do not leak sensitive content.
10. Docs, examples and operational instructions are updated.
11. The reviewer records test commands and results.
12. Architect/product owner accepts the work.

## Architecture change control
- Write an ADR before changing module boundaries, storage, worker topology, security authority or runtime stack.
- ADR states context, options, evidence, decision, consequences and revisit triggers.
- A rejected or superseded ADR remains in history.
- No code merges while an architecture-critical decision is unresolved.

## Test pyramid
- Unit: domain invariants, policy, state machines, schema validation.
- Integration: SQLite repositories/migrations, API boundaries, Ollama adapter via controlled fake server plus optional local smoke test, worker lease behavior.
- Contract: OpenAPI and cross-module schema compatibility.
- End-to-end: task -> agent -> approval -> action adapter with isolated fake adapter.
- Security: prompt injection, unauthorized tool invocation, cross-origin requests, secret redaction, path traversal, malformed payloads and replay.
- Recovery: API restart, worker kill/reclaim, database backup/restore, cancellation and retry.

## Evidence standard
A passing result must include the exact command, environment, exit code and summary. A mocked test is not evidence that a live external service works. A code stub is not a completed feature. A generated plan is not execution. Performance statements require measured workload and hardware context.

## Change review checklist
- Does change preserve module ownership?
- Is there a contract or migration change?
- Does it increase authority or data exposure?
- What happens on duplicate delivery, crash, timeout and cancellation?
- Are logs and audit fields privacy-safe?
- Are tests deterministic and reproducible?
- Is rollback/recovery documented?
