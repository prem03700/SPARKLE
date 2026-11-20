# ADR-0017: Local-private source and evidence knowledge store

- **Status:** Accepted
- **Date:** 2026-11-17

## Context

SPARKLE needs a traceable knowledge layer distinct from personal memory. Source identity, content hashes, retrieval time, access restrictions, derived chunks and claim-level evidence must remain linked.

## Decision

The first Knowledge Engine release stores user-created source metadata and user-supplied UTF-8 text documents locally. Each source is local-private and carries a sensitivity label. Documents are SHA-256 content-hashed, deterministically chunked with source offsets, and indexed in SQLite FTS5. Repeated ingestion of identical content under the same source returns the original document.

Claims are separate records. A claim must reference one or more evidence chunks with a relation (`supports`, `contradicts`, or `context`) and bounded offsets. Claims begin unverified; only the local user can verify a claim, and verification requires at least one supporting evidence link. Generated/model output cannot automatically verify a claim.

A dedicated, revocable `knowledge_persistence` consent is required for writes. Reads and deletion remain available to the local user after consent revocation. Source deletion purges document text, chunks, FTS entries and evidence links. Claims with no remaining evidence are purged; verified claims that lose all supporting evidence are returned to unverified. Audit records contain metadata only.

## Consequences and limits

- Source locators are descriptive metadata only; the service never fetches URLs or remote content.
- This slice accepts UTF-8 text only; PDF/Office parsing, file upload, web connectors, semantic indexing, agent knowledge grants and automatic claim extraction are not included.
- SQLite FTS5 is the only retrieval backend in this release.
- The Knowledge Engine is local single-user functionality, not remote multi-user storage.
