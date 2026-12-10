---
title: Explain malformed snapshot manifests before restore
type: fix
date: 2026-12-10
depth: lightweight
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Explain malformed snapshot manifests before restore

## Goal Capsule

Operators get a field-specific snapshot error before a malformed manifest can create a destination parent or staging directory. The task and repository behavior govern compatibility. The worker delivers local commits and test evidence for the orchestrator.

## Product Contract

### Requirements

- R1. The public restore entry point raises `SnapshotError` for malformed JSON roots, format or schema stamps, journal digests, corpus summaries, and projection declarations used by restore.
- R2. Accept legacy summaries without proposal fields and current summaries with the complete proposal field set. Continue to rebuild early v1 snapshots without projection file digests and require digests when explicitly copying their projection.
- R3. Leave the snapshot and destination untouched when manifest validation fails.

## Planning Contract

Validate the decoded manifest in `read_snapshot_manifest` and check copy eligibility before any destination writes in `restore_storage`. Use the writer and `_summary_matches` in `src/folio_insights/storage/backup.py` as the shape contract. Validate strict integer types, lowercase SHA-256 digests, and the journal and proposal empty-head sentinels. Proposal fields are all-or-none across corpus summaries. Validate the projection inclusion flag and any file digest map, including relative paths. Early v1 file digest maps were absent before `bc961bc`. Restore uses the projection inclusion flag and file digest map, while the projection watermark and TBox stamps are informational.

## Implementation Units

### U1. Cover and enforce the manifest contract

- **Requirements** R1–R3.
- **Files** `tests/storage/test_snapshot_manifest.py` and `src/folio_insights/storage/backup.py`.
- **Execution note** Run the table-driven fixture tests against the old loader before making the fix.
- **Test scenarios** Exercise malformed roots and nested fields through public restore, inspect the typed diagnostic, guard destination directory creation, and compare snapshot contents. Read valid dictionary fixtures covering current, pre-ledger, projection-free, and early v1 included projection shapes. Exercise the copy-mode refusal for an early v1 manifest before staging begins.
- **Verification** Run the focused matrix and repository fast suite. Existing restore and proposal-ledger tests cover the real journal and projection path.

## Verification Contract

Use the installed interpreter and the worktree sources. Run pytest serially under the worker memory cap with a 120-second per-test timeout and the known-hanging measurement test deselected. Compare unexpected failures against the scout base.

## Definition of Done

The focused matrix passes, repository gate results and baseline comparisons are recorded, and the plan, implementation, and tests are committed by explicit path.
