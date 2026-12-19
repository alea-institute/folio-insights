---
title: Preserve bridge manifest record boundaries after an interrupted append
type: fix
date: 2026-12-10
depth: lightweight
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Preserve bridge manifest record boundaries after an interrupted append

## Goal Capsule

Keep earlier bridge provenance and the next successful append readable after an interrupted write. Retrying the successful append must leave the same rows visible.

## Product Contract

- R1. Appending to a nonempty bridge manifest that lacks a terminal newline starts the new record on its own line. A torn record is skipped, including one interrupted within a UTF-8 character.
- R2. A valid final record without a newline remains readable before and after the next append. Replaying the new entry adds zero rows and leaves the manifest bytes unchanged.

## Planning Contract

- Check the last byte of the manifest through the append descriptor while holding the existing writer lock. Prefix the existing payload with a newline when the final byte requires it. Keep the size check, write, sync, and cache update in that locked section.
- Decode each line independently so a UTF-8 decoding error in a torn record cannot hide earlier or later rows. Use the existing shared reader for deduplication and manifest lookup.

## Implementation Units

### U1. Frame new records independently

- **Files** `tests/bridge_ingest/test_manifest_framing.py` and `src/folio_insights/bridge_ingest/manifest.py`.
- **Execution note** Add synchronous tests first and run them against the current implementation before changing the writer or reader.
- **Scenarios** Seed temporary manifests with synthetic entries. Exercise a torn JSON tail, a torn UTF-8 character, and a complete final record with its newline removed. Check exact visible rows before and immediately after appending, then verify a replay adds zero rows and preserves the file.

## Verification Contract

Run the focused file without conftest, then run `tests/bridge_ingest/` and any directly affected tests using the existing interpreter with worktree sources. Run serially with a 120-second pytest timeout and an 8 GB memory cap. Compare failures in existing tests on the base. The orchestrator runs the README fast suite on the host with the known hanging measurement test deselected.

## Definition of Done

The focused tests establish the regression and pass with the fix. The plan and tested patch are committed locally, and the worker report records suite results and any base failures.
