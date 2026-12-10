---
title: Share concurrent bridge status record scans
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Share concurrent bridge status record scans

## Goal Capsule

- Concurrent status requests for the same corpus version share one enumeration of its shard records.
- Use a cancellation-isolated scan task and retain the bounded completed cache (KTD1).
- Deliver local commits and verification evidence from the assigned worktree. The orchestrator owns publication.

## Product Contract

### Summary

Status lookups should reuse work as soon as a scan starts for the same corpus version.

### Problem Frame

At `f5fc29d`, `src/folio_insights/bridge_ingest/status.py` fills the completed cache after awaiting shard iteration, so every overlapping miss starts its own full enumeration.

### Requirements

- R1. Readers of the same resolved root, corpus name, and journal head share an in-progress scan.
- R2. Distinct roots, names, and heads can progress independently. A new head builds its own index.
- R3. Cancelling a reader leaves the scan available to other readers. A failed scan can be retried by a later reader.
- R4. Preserve the completed cache bound and the forward and inverse relationship results.

## Planning Contract

### Key Technical Decisions

- KTD1. Keep one pending task per event loop and scan key. Shield each await and clean up pending entries on completion, failure, or task cancellation.
- KTD2. Retain one completed entry per corpus key. Guard publication against an older overlapping scan displacing a newer cached result.

## Implementation Units

### U1. Coalesce status record scans

- **Goal** Share concurrent work and preserve per-head results.
- **Requirements** R1–R4.
- **Files** `src/folio_insights/bridge_ingest/status.py` and `tests/bridge_ingest/test_record_index_concurrency.py`.
- **Approach** Separate scan coordination from relationship extraction. Use the existing completed-cache insertion and eviction helper (KTD1, KTD2).
- **Execution note** Write and run the event-barrier tests against the existing code first.
- **Test scenarios**
  - Two readers overlap on one head and get the same forward and inverse mappings after one enumeration.
  - A later head completes while an older head is blocked, and the newer result remains cached after the old scan finishes.
  - Different corpus roots or names progress while another scan is blocked.
  - Two overlapping readers receive one scan failure and a later reader succeeds after a fresh enumeration.
  - Cancel the first reader with both readers waiting and let the other reader finish with one enumeration.
- **Verification** The fake shard iterator proves scan coordination without requiring a real corpus or model.

## Verification Contract

- Run the focused concurrency tests with conftest loading disabled and asyncio mode enabled.
- Run the README's fast pytest suite serially with a 120-second timeout and the named base hang deselected. Compare failures against the base.

## Definition of Done

- The focused tests confirm the original race and pass after implementation.
- The full available gate and base comparisons are recorded in the worker report.
- Only the plan, implementation, and requested regression tests are committed.
