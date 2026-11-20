# ADR-0004: Proposal, policy, approval, then execute

- **Status:** Accepted
- **Date:** 2026-11-16
- **Deciders:** Founder / Chief Software Architect

## Context
SPARKLE is intended to execute authorized operations. LLMs can produce incorrect or manipulated instructions and cannot be trusted to authorize their own actions.

## Decision
Execution is a distinct capability boundary. Agents submit typed action proposals. Governance classifies risk and checks permissions. Consequential, external, destructive or irreversible actions require explicit user approval bound to an immutable action digest. Only an approved, scoped adapter can execute. No generic arbitrary-shell capability is enabled by default.

## Consequences
Positive: human authority, traceable intent and reduced prompt-injection blast radius. Negative: more workflow steps and approval UX; adapters need typed schemas and idempotency.

## Revisit when
New action classes are introduced; each requires an explicit risk classification and policy review.
