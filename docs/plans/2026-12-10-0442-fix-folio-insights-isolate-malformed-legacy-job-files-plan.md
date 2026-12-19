---
title: Isolate malformed legacy job files - Plan
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Isolate malformed legacy job files - Plan

## Goal Capsule

Keep the legacy job import running when individual snapshots have invalid JSON shapes or values. The worker verifies the queue tests locally. The orchestrator runs the documented suite on the host.

## Product Contract

### Summary

Report a concise skip reason for each malformed file and import valid snapshots throughout the directory.

### Problem Frame

`src/folio_insights/jobs/legacy.py` assumes decoded JSON is a mapping. Counter and activity conversions can also raise before SQLite receives the snapshot, leaving later files unprocessed.

### Requirements

- R1. Return one outcome per file and report the invalid field or shape when an input cannot be imported.
- R2. Reject a malformed snapshot before writing its job or activity to SQLite.
- R3. Valid snapshots stay ineligible for leasing and a repeat import creates no duplicate jobs.

## Planning Contract

- KTD1. Validate and normalize the snapshot at the importer boundary before calling `SQLiteJobQueue.import_snapshot`, which already handles imported history and repeat writes.
- KTD2. Keep the existing defaults for missing or null counters and activity, integer strings, and the timestamp fallback. Reject unsupported shapes or counter values with field-specific reasons.

## Implementation Units

### U1. Validate each legacy snapshot

- **Files** `tests/jobs/test_queue.py` and `src/folio_insights/jobs/legacy.py`.
- **Execution note** Write the SQLite regression first and demonstrate that it fails against the unchanged importer.
- **Test scenarios** Put a valid file before and after a batch with a non-object root, invalid activity shapes, and unsupported values for both counters. Check ordered outcomes, persisted jobs and activity, a repeat import, and an empty lease.

## Verification Contract

Run `pytest --noconftest tests/jobs/test_queue.py -k legacy --timeout=120` and then the same queue test file without the selector, using the installed project interpreter and this worktree's source. The host gate is the README command `pytest -m "not slow and not gate5"`.

## Definition of Done

The focused tests pass, the committed change covers R1–R3, and the worker report records the regression failure on the base and the pending host gate.
