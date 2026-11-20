# ADR-0011: User-managed agent memory grants

- **Status:** Accepted
- **Date:** 2026-11-17
- **Context:** Registered agents are known capabilities, not trusted principals. Memory access must be default-deny and explicitly controlled by the user.
- **Decision:** The user grants a registered agent access per memory scope, with category allowlist, maximum sensitivity, independent read/propose capabilities, optional expiry and revocation. Grant creation requires an initialized profile and active local memory-persistence consent. Revocation remains available after consent is withdrawn. Agent reads return only approved, non-expired memories within the grant. Every agent proposal must remain proposed and require user approval; this revision implements the authorization gate only, not the proposal adapter.
- **Trust boundary:** Agent identity is supplied only by trusted orchestration code. No public endpoint accepts an agent identity to retrieve memory. Registry membership alone never authorizes access.
- **Audit:** Grant lifecycle events record identifiers and scope metadata only; memory content is excluded from audit and outbox payloads.
- **Consequences:** No agent memory access is enabled by default. A later orchestration integration must construct the trusted actor, call the grant service, and preserve approval-before-retrieval semantics. Expiry cleanup and a grant-management UI remain follow-up work.
