---
title: Reject Duplicate Keys in Readiness Extraction Evidence
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Reject Duplicate Keys in Readiness Extraction Evidence

## Goal Capsule

Readiness users should see unavailable extraction coverage when a saved JSON object defines the same field twice. Validate field names during decoding and use the existing invalid-input reporting path. This work is one local fix with its regression tests. The orchestrator owns delivery.

## Product Contract

### Problem Frame

At the checked-out `origin/master` (`7a237b0`), plain JSON decoding in `src/folio_insights/readiness.py` keeps the last value of repeated object keys. A conflicting `anchor_verified` field can therefore be counted as verified.

### Requirements

- R1. Reject duplicate keys at any depth in extraction JSON before calculating coverage.
- R2. Report only the existing content-free `extraction_invalid` diagnostic for the ambiguous extraction input and leave its coverage unavailable.
- R3. Preserve the distinct `incomplete` and `empty` statuses for valid partial and empty input.
- R4. Cover a repeated top-level count, conflicting nested anchor flags, and a valid control with raw JSON fixtures.

### Scope Boundaries

The change applies to the readiness report’s extraction reader. Other evidence readers and the report schema are outside the scope.

## Planning Contract

### Key Technical Decisions

- KTD1. Use the standard JSON decoder’s object-pair hook in the extraction reader. It receives the full sequence of keys for every object before a dictionary can collapse duplicates. Raise a value error through the existing sanitized input handler.

## Implementation Units

### U1. Reject repeated object keys during extraction decoding

**Goal and requirements**

Enforce R1–R4 through the report builder.

**Files**

Modify `src/folio_insights/readiness.py` and `tests/readiness/test_extraction.py`. Add `extraction_duplicate_total_units.json`, `extraction_duplicate_anchor_verified.json`, and `extraction_valid.json` under `tests/readiness/fixtures/`.

**Approach**

Apply KTD1 at the extraction decode boundary. Follow the existing `_read_selected` error mapping. Add the fixture tests and observe the expected failures before changing the reader.

**Test scenarios**

- Repeat `total_units` and make its final value match the emitted row count. The report should mark extraction invalid and leave coverage unavailable.
- Give one row both `false` and `true` for `anchor_verified`. The report should give the same invalid result, with no emitted count or anchor fraction.
- Give each field a unique name in a complete extraction. The report should show available coverage with the recorded anchor fraction.
- Keep exercising the existing partial and empty cases with their distinct statuses.

## Verification Contract

Run the focused readiness tests and the README’s fast suite with the installed Python environment. Keep the model cache offline. Compare broad failures against the starting revision and record exact counts and exit statuses in the worker report.

```bash
SCOUT_REPOS='/home/damienriehl/Coding Projects'
PYTHONPATH=src:. "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/readiness/test_extraction.py
PYTHONPATH=src:. HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider -m 'not slow and not gate5'
```

## Definition of Done

The two duplicate fixtures fail with the original reader and pass with the fix. Valid extraction evidence keeps its existing coverage semantics. Commit the plan and implementation in focused local commits after the applicable test runs.
