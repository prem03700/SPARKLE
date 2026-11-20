# ADR-0010: User-Controlled Memory Lifecycle

- **Status:** Accepted for the local single-user milestone
- **Date:** 2026-11-17

## Context

Memory schema tables existed, but no application service enforced explicit approval, provenance, retrieval visibility or content purge. Model output must never silently become a durable user fact.

## Decision

1. Memory writes require a profile and affirmative memory_persistence consent scoped to local.
2. User-submitted memories enter proposed; they are excluded from active retrieval and the FTS index until the user approves them.
3. The API accepts user statements and user-initiated proposals sourced from a real assistant message in the local conversation store. The source message is validated, its ID and excerpt are preserved, and the user must still submit and approve the proposal. Agent-originated proposals are not exposed until agent grants and actor identity are integrated.
4. Every proposal creates a version, origin provenance, content hash, content-free audit record and transactional outbox event. Audit/outbox payloads contain identifiers and metadata, not memory text.
5. Approval re-checks consent and changes status to active; only active, non-expired memories are indexed in FTS5 and returned by search.
6. Users can inspect, reject and purge their own records. Revoking memory consent blocks new proposals and approvals but does not block access, rejection or deletion of existing data.
7. Purge removes FTS entries, all version content/value/hash fields, provenance excerpts/source references and embeddings. A content-free tombstone and audit/outbox metadata remain.
8. Retrieval is user-only in this milestone. Agent retrieval requires explicit, expiring, revocable grants and sensitivity filtering before any agent endpoint is exposed.
9. No automatic extraction, contradiction resolution or agent memory writes are included in this vertical slice. A user may explicitly prefill a proposal from an assistant response; the source message is validated and preserved in provenance, and this is not automatic memory creation.

## Consequences

Positive: memory is consent-gated, user-reviewed, provenance-bearing and purgeable. Proposed content cannot be retrieved as approved memory. Consent revocation does not lock the user out of their own data.

Negative: no agent memory API, semantic retrieval, deduplication or conflict workflow yet. FTS5 is lexical retrieval only.

## Verification

The memory API tests cover consent gating, proposal invisibility, approval, FTS search, consent revocation, rejection, access, conversation-source validation and content purge. The schema is supplied by migration 0004_memory_engine; no new tables were required.
