# ADR-0012: Explicit memory context in orchestration

- **Status:** Accepted
- **Date:** 2026-11-17
- **Context:** A workflow must not receive personal memory merely because it exists or because an agent is registered. A workflow-level request also must not bypass each agent's grant.
- **Decision:** TaskSubmission.memory_access is an explicit, optional request containing scope, lexical query and result limit. It is absent by default. When present, orchestration resolves each task's agent identity from its persisted, registry-validated task row and asks the memory grant service to authorize retrieval before dispatch. Only grant-filtered, active and approved memory records are attached to the task input as authorized_memory_context. Filtering is enforced in the database query before memory content is loaded, and each returned record generates a content-free memory.agent_read audit event. User context cannot set this reserved field.
- **Idempotency:** A workflow idempotency key is bound to goal, budget, task count and persisted task input, including context and memory-access request. Reusing the key with different context or memory scope/query is rejected.
- **Failure behavior:** Missing consent or an insufficient/expired/revoked grant fails the affected task closed. No memory is silently omitted and no fallback bypass exists.
- **Consequences:** This is a local workflow integration. It does not yet implement agent-originated memory proposal persistence, dynamic delegation authorization, or an agent-specific grant UI. Memory content is exposed only to tasks whose registered agent has an active matching grant and only when the workflow explicitly requests it.
