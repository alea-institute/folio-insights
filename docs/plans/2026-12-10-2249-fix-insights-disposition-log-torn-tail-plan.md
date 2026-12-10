---
title: Protect Polysemy Disposition Logs from Torn Writes - Plan
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Protect Polysemy Disposition Logs from Torn Writes - Plan

## Goal Capsule

Keep the disposition log readable when a previous write was interrupted. Use a local writer lock on the log file. The task requirements govern the implementation, and the repository's test instructions govern the local gates. Deliver local commits for the orchestrator to review.

## Product Contract

### Summary

Reject new appends after an incomplete last record. A complete record at EOF can be followed by another append even if its newline is missing.

### Problem Frame

At the verified base, `append_disposition` appends immediately. If the last line ends partway through a JSON value, the next write joins it and makes both records unreadable.

### Requirements

- R1. Leave existing bytes intact on refusal and report the one-based line number without exposing any record fields.
- R2. Hold one exclusive local writer lock from reading the tail through flushing the append.
- R3. Preserve support for complete records, including legacy records, blank lines, and complete records without a final newline.

## Planning Contract

### Key Technical Decisions

- KTD1. Lock the open log file with the same descriptor used for the append. This follows the repository's use of `flock` for local writer coordination in `src/folio_insights/measurement/corpus.py`.
- KTD2. Check the last nonblank line for complete UTF-8 JSON. Scope the check to the append boundary and retain the reader's existing schema and blank-line handling. Append a separator whenever the existing final line lacks a terminator.
- KTD3. Scan the log line by line to keep the last record and its line number. This keeps memory proportional to a line and fits the small checked-in log.

## Implementation Units

### U1. Add synthetic boundary regressions

Extend `tests/polysemy/test_dispositions_jsonl.py` for R1–R3. Run the regressions before editing the writer to establish the failure on the base behavior.

- An incomplete last record, including one with a partial UTF-8 character, raises a line-specific validation error and leaves the log byte-for-byte intact.
- A complete final record without a newline is followed by a separator and a readable new record.
- Competing writers produce readable, distinct records from a shared log.
- A newline-terminated legacy log keeps its original bytes and remains readable after the append.

### U2. Validate and append under one lock

Update `src/folio_insights/polysemy/dispositions.py` after U1. Apply KTD1–KTD3 within `append_disposition` and keep the existing rationale validation. Commit U1 and U2 together so the regression commit is green.

## Verification Contract

Run the disposition and false-positive gate fixture tests and the README's documented fast suite using the installed environment from this worktree. Compare any documented-suite failures against the unchanged base.

## Definition of Done

The synthetic cases pass, the false-positive gate fixtures pass, and the untracked worker report records both commit IDs, gate results and any host follow-up.
