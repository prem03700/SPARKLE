# ADR-0001: Greenfield modular monolith

- **Status:** Accepted
- **Date:** 2026-11-16
- **Deciders:** Founder / Chief Software Architect

## Context
SPARKLE Gen 4 must be independent of Gen 3 and support multiple domain engines without imposing distributed-systems complexity on a local-first, initially single-user product.

## Decision
Build a new modular monolith with clear module ownership, public contracts, independent migrations and isolated worker processes for durable or high-risk jobs. Do not reuse Gen 3 implementation code.

## Consequences
Positive: simple local deployment, low operational burden, easier transactional consistency, clear future extraction boundaries. Negative: requires discipline to prevent cross-module coupling; a shared runtime can create noisy-neighbor risks, mitigated through worker isolation and budgets.

## Revisit when
Measured resource contention, independent scaling, security isolation, or release cadence demonstrates the need for a separately deployed service.
