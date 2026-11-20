# ADR-0013: Agent-originated memory proposals

- **Status:** Accepted
- **Date:** 2026-11-17
- **Context:** Agents may discover durable facts, but model output is untrusted and must never become active personal memory automatically.
- **Decision:** Workflow submission may include an explicit memory_proposals request with scope and a bounded maximum proposal count. Before dispatch, orchestration checks the persisted task agent's active grant and local memory consent. The worker may return a memory_proposals array; orchestration validates the full task result before processing, validates each strict candidate, rechecks the grant, enforces category and sensitivity ceilings, and stores the batch atomically as proposed memories.
- **Approval:** Agent proposals use source_type=agent and retain agent/task provenance. They never enter FTS retrieval until the user explicitly approves them through the existing Memory API/UI. Agents cannot approve, reject, edit, or delete user memories.
- **Idempotency and recovery:** Proposal IDs are deterministic from task ID and proposal index. Repeated delivery with identical content replays the same proposal; changed content at the same index is rejected. The orchestrator sanitizes worker output before dependent tasks consume it and recovers proposal persistence if a process stops after the worker checkpoint.
- **Audit:** Proposal audit and outbox events contain IDs, task/grant references and classification metadata only; no memory content is copied into event payloads.
- **Consequences:** This supports agent-originated, user-reviewed proposals in the local single-user workflow. It does not enable autonomous memory approval, arbitrary agent memory APIs, or remote/multi-user identity. Workflow UI and broader adversarial testing remain follow-up work.
