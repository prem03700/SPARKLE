# ADR-0008: Consent-Gated Local Conversations

- **Status:** Accepted for the local single-user milestone
- **Date:** 2026-11-17

## Context

The Intelligence Gateway is available internally, but model output must not become a tool authority. Conversation persistence also contains personal data and should not be silently enabled before the user establishes a profile and grants the relevant processing consent.

## Decision

1. Persist conversations and user/assistant messages in SQLite, owned by the local profile.
2. Do not create a conversation until the explicit local profile exists.
3. Require an unexpired `local_model_processing` consent scoped to `ollama` before storing a prompt or invoking a model. No consent means no model call and no message persistence.
4. Construct the inference request internally with a fixed system instruction, bounded recent history (20 messages), `allow_remote=false`, and no tool/function surface.
5. Treat all model output as untrusted. The response contract labels assistant output `output_trust=untrusted`; it cannot authorize actions.
6. Persist the user message before inference. If the local provider fails, return a machine-readable failure and do not fabricate an assistant answer; the user message remains available for retry.
7. Do not persist hidden reasoning. Store only user-visible user/assistant messages.
8. Deleting a conversation deletes its messages through the owned relationship and database cascade.

## Consequences

Positive: user consent gates model processing, local-only inference is explicit, provider outages are surfaced, and model text is isolated from execution authority.

Negative: the first implementation is synchronous and local-only; retention controls and identity-to-memory governance remain future work. Idempotent turn retries are specified separately in ADR-0009. The first React chat surface is now wired to this API, but has no browser end-to-end test yet. Live Ollama inference is not certified by the default test suite.

## Verification

`tests/conversations/test_conversation_api.py` verifies consent gating, local-only request construction, untrusted output labeling, persistence, deletion and honest provider failure. Migration: `0007_conversations`.
