# ADR-0016: Agent-originated governed action proposals

- **Status:** Accepted
- **Date:** 2026-11-17

## Context

Specialist agents need a constrained way to request host actions without acquiring approval or execution authority. Model output is untrusted and must not determine its own identity, workspace root, permissions, or approval state.

## Decision

A workflow must explicitly opt in and bind action proposals to a user-selected workspace ID and a small proposal budget (1–3). The persisted task agent ID is authoritative. Model output is limited to action type, adapter ID, parameters, and a rationale summary. The adapter must be in the agent manifest's `allowed_tools`; every adapter-declared capability must have an active user-issued grant. Registered adapter input schemas validate parameters. The server generates deterministic idempotency keys from task ID and proposal index, and derives effect metadata from the adapter specification.

Proposals are persisted in Governance and remain subject to separate user approval and explicit execution confirmation. The agent cannot approve, execute, grant itself capabilities, or alter its allowlist. Raw model proposal payloads are removed from task output; only proposal IDs are returned. Crash recovery replays persistence using the same idempotency keys.

Agent manifests remain empty by default. No default agent receives an action adapter in this release.

## Consequences

- No action proposal is persisted without explicit workflow opt-in, an adapter allowlist entry, and all required active grants.
- Capability grants are necessary but not sufficient: the static manifest allowlist is an independent gate.
- Approval and execution remain separate user actions.
- Workspace validity and path confinement are rechecked by the execution boundary before side effects.
- This integration does not provide a general shell or arbitrary command adapter.
