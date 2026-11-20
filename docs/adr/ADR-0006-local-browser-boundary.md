# ADR-0006: Local Browser Session Boundary

- **Status:** Accepted for local single-user development deployment
- **Date:** 2026-11-17

## Context

SPARKLE's API binds to loopback and is consumed by a local browser/PWA. Loopback binding alone does not prevent a hostile website from attempting cross-origin requests against a service listening on the user's machine. Browser mutations therefore need an explicit origin and CSRF boundary. This is not a remote multi-user authentication system.

## Decision

1. Allow only configured browser origins and local Host names.
2. Apply a strict CORS allowlist; credentials are not enabled.
3. Issue an ephemeral, per-process bearer token only to a configured browser Origin through `GET /api/v1/session`.
4. Require a bearer token for all private `/api/v1` reads and writes. Mutations additionally require an allowlisted Origin.
5. Keep the token in process memory. It rotates when the API process restarts and is not written to disk or logs.
6. Keep liveness/readiness and session-bootstrap GET endpoints available without a session token. Session bootstrap accepts an allowlisted Origin or same-origin Referer.
7. Continue to bind the API to loopback. Do not expose this deployment model to LAN/WAN clients.

## Security boundary and limitations

This control mitigates cross-origin browser writes. It does not authenticate users or defend against malicious code already running as the same operating-system user; such code can obtain a local session. A future multi-user, LAN, remote, or connector-facing deployment requires real user authentication, authorization scopes, session expiry/revocation and a reviewed secret-storage design before exposure.

## Consequences

Positive: browser writes require two independent signals (trusted Origin and unpredictable process-local token); no long-lived secret is persisted; CORS is explicit.

Negative: frontend mutations must bootstrap and attach the token; API clients need a trusted local session; process restart invalidates existing tokens. The current UI is read-only and does not yet consume this session contract.

## Verification

`tests/test_security_boundary.py` covers session issuance, hostile origins, missing bearer token, valid token pass-through, non-loopback client rejection, Referer bootstrap and CORS preflight. The HTTP inference endpoint remains intentionally absent.
