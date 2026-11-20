# ADR-0003: Durable task processing with isolated workers

- **Status:** Accepted
- **Date:** 2026-11-16
- **Deciders:** Founder / Chief Software Architect

## Context
Agent tasks and model calls may be long-running, fail, restart or require human approval. In-memory background tasks cannot provide durable state.

## Decision
Persist task state and dispatch work to isolated worker processes using leases, heartbeats, bounded retries, idempotency and cancellation. Assume at-least-once delivery. Keep task state authoritative in SQLite.

## Consequences
Positive: restart recovery, inspectable task lifecycle, isolation from API event loop. Negative: lease expiry, duplicate delivery and concurrency require careful handling; SQLite write concurrency must be bounded.

## Revisit when
Queue throughput or concurrency measurements justify a dedicated broker, or a stronger isolation requirement needs another worker boundary.
