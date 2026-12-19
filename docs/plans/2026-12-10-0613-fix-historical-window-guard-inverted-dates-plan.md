---
title: Guard Historical Valid-Time Windows - Plan
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Guard Historical Valid-Time Windows - Plan

## Goal Capsule

Callers receive a Phase 9 valid-time window only when the supplied historical dates support it.

## Product Contract

### Problem Frame

`infer_valid_time` can construct an empty or inverted window when a case is overruled on or before its decision date or a publication is superseded on or before January 1 of its publication year.

### Requirements

- R1. Return `None` when the supplied end date is on or before the start date for a case, restatement, or treatise.
- R2. Preserve the evidence and UTC half-open boundaries for valid closed and open-ended windows.

## Planning Contract

- KTD1. Follow the statutory repeal check in `src/folio_insights/frameworks/valid_time.py`. Compare dates in the two source-specific branches before constructing a window. Keep the validation at inference, where the source metadata defines the interval.

## Implementation Units

### U1. Reject empty and inverted historical windows

- **Requirements** R1 and R2.
- **Files** `tests/frameworks/test_valid_time.py` and `src/folio_insights/frameworks/valid_time.py`.
- **Regression tests** Cover same-day and earlier overruling, and supersession before and on January 1 for both publication kinds. Confirm those cases fail before adding the guards.
- **Valid windows** Assert exact bounds and evidence for later closing dates and missing closing dates across all three source kinds. Check inclusion at the start, exclusion before the start and at a supplied end, and inclusion immediately before that end.

## Verification Contract

Run the focused valid-time file with the installed interpreter and serial pytest with `--timeout=120`. Before committing, also run the detector and storage test files that directly import the changed module. Use the worker's offline limits and compare unexpected failures against `origin/master`.

## Definition of Done

The regression cases fail on the original source and pass with the guards. The valid and open-ended controls pass. Record the commit and test results in the untracked worker report.
