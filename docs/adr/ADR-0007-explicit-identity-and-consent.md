# ADR-0007: Explicit Identity, Confirmed Preferences and Consent Ledger

- **Status:** Accepted for the local single-user milestone
- **Date:** 2026-11-17

## Context

SPARKLE needs persistent user context, but inferred facts must not silently become identity or preferences. Identity is the user's explicit profile. Memory is a separate evidence-bearing store for facts and events. Consent must be an affirmative, auditable decision rather than an implicit default.

## Decision

1. Use a single local owner (`user_id=local`) for this deployment. No account registration or remote multi-user identity is implied.
2. Do not create a profile automatically. The profile exists only after an explicit user POST.
3. Profile updates require an expected version and use an atomic compare-and-update to reject stale writes.
4. Store preferences only when the request explicitly asserts `confirmed_by_user=true`. Store a sensitivity label and mark the source as `explicit_user`.
5. Bound preference JSON values to 8 KiB. Preference values are never written to request logs.
6. Record consent as append-only decisions (`granted`, `denied`, `revoked`) scoped by purpose and resource. No consent record means not allowed.
7. A later denial or revocation supersedes earlier grants. Expired grants are not allowed.
8. Agents cannot write identity or consent records directly. Future agent proposals must pass through a user-facing review flow.

## Consequences

Positive: explicit identity is separated from inference; stale profile writes fail; consent is auditable and deny-by-default; user-controlled preference updates have bounded payloads.

Negative: the current model is single-user and local-only; conversation persistence and memory/identity reconciliation are still separate work. There is no remote account system.

## Verification

`tests/identity/test_identity_api.py` covers explicit profile creation, version conflicts, confirmed preference writes, deletion, no-default consent, grant and revocation behavior. The migration is `0006_identity_engine`.
