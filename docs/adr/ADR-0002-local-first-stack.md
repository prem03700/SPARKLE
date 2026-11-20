# ADR-0002: Local-first application and persistence stack

- **Status:** Accepted
- **Date:** 2026-11-16
- **Deciders:** Founder / Chief Software Architect

## Context
The initial product is a personal AI ecosystem running on the user's own workstation. Privacy, cost control and availability without a mandatory cloud are core goals.

## Decision
Use FastAPI/Python, React/TypeScript, Tauri desktop, responsive PWA, SQLite and an Ollama provider adapter. Bind the API to loopback by default. Database migrations are mandatory.

## Consequences
Positive: local control, lower recurring costs, simple deployment and local inference. Negative: local API/PWA connectivity is more complex on mobile; SQLite is a single-host database; local model quality and hardware limits vary. These are explicit constraints, not reasons to pretend the system is cloud-scale.

## Revisit when
Evidence shows multi-device synchronization, concurrent writes, tenant isolation or availability requirements that SQLite/local deployment cannot satisfy.
