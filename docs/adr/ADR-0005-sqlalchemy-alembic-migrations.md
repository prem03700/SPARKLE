# ADR-0005: SQLAlchemy and Alembic for SQLite persistence

- **Status:** Accepted
- **Date:** 2026-11-16
- **Deciders:** Founder / Chief Software Architect

## Context
The application needs explicit schema ownership, repeatable migrations, foreign-key enforcement and a maintainable repository boundary.

## Decision
Use SQLAlchemy 2.x for connection/session and Alembic for forward schema migrations. SQLite remains the initial database. Enable foreign keys and bounded busy timeout on each connection. Do not create speculative domain tables; each module adds its schema with its milestone.

## Consequences
Positive: explicit migrations, typed models, testable repositories and future database adapter options. Negative: additional dependencies and ORM complexity. Domain modules must not leak ORM entities through API contracts.

## Revisit when
SQLite concurrency, portability, or query complexity demonstrates that another persistence approach is materially better.
