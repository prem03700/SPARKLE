# ADR-0009: Idempotent Conversation Turns with Recovery Leases

- **Status:** Accepted for the local single-user milestone
- **Date:** 2026-11-17

## Context

Browser retries, network disconnects and local provider failures must not create duplicate visible turns. Inference is an external side effect relative to SQLite and cannot be made exactly-once by a database transaction.

## Decision

1. Every message submission requires an `Idempotency-Key` scoped to a conversation. The server stores a SHA-256 hash of the submitted content; reusing a key with different content returns HTTP 409.
2. A unique database constraint reserves one turn per `(conversation_id, idempotency_key)`. The record has `pending`, `complete` or `failed` status and a 180-second recovery lease.
3. A duplicate request for a completed turn returns the original user/assistant messages and `replayed=true`; it does not invoke the model again.
4. A duplicate request while the lease is active returns HTTP 409 with `Retry-After`. A failed or expired turn can be reclaimed atomically and retried with the same key.
5. The user message is persisted once and reused across retries. Provider failure marks the turn failed and preserves the user message.
6. Model inference is at-least-once across process crashes: if a process crashes after the provider completes but before the assistant result is committed, a retry may invoke the model again. The persistence/API layer prevents duplicate visible messages but does not claim exactly-once model execution.
7. The browser retains the idempotency key and draft after an error, allowing a retry to resume the same turn.

## Consequences

Positive: duplicate submissions are safely replayed, key/content mismatch is rejected, failed turns are retryable, and visible message persistence is deduplicated.

Negative: idempotency records are retained with the conversation; active leases may delay retry; provider inference can repeat after a crash window. A later distributed runtime may replace the fixed lease with heartbeat-based ownership and explicit worker fencing.

## Verification

`tests/conversations/test_conversation_api.py` covers replay, mismatched content rejection, provider failure, retry with the same key and single user-message persistence. Migration: `0008_conversation_idempotency`.
