---
title: End statutory version windows at repeal
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# End statutory version windows at repeal

## Goal Capsule

As-of lookups for enacted texts should return versions only within the timeline supported by their metadata. Deliver local commits and offline verification evidence for the orchestrator.

## Product Contract

### Summary

Use repeal as the exclusive end of the final version window for statutes, regulations, and rules.

### Problem Frame

`statute_windows` currently accepts every amendment after effectiveness. An amendment after repeal extends the preceding window beyond repeal and creates a final window whose end precedes its start.

### Requirements

- R1. Emit ordered, nonempty half-open windows. Keep only distinct amendment dates strictly after effectiveness and strictly before repeal when present.
- R2. End the final window at repeal. Emit no windows when repeal is at or before effectiveness.
- R3. Preserve UTC boundaries, evidence strings, and selection of the latest supported version when the caller supplies no as-of date. A supplied date at or after repeal selects no window.

## Planning Contract

- KTD1. Filter dates while building the version starts so both the direct window API and `infer_valid_time` use the same boundaries. Reuse sorting, deduplication, and evidence construction.
- KTD2. Exercise the public date functions directly in a pure pytest module. The framework storage examples cover ordinary timelines where every amendment precedes repeal.

## Implementation Units

### U1. Bound version windows by repeal

Covers R1–R3. Start with failing regression tests in `tests/frameworks/test_valid_time.py`, then adjust `src/folio_insights/frameworks/valid_time.py`.

Use synthetic dates with unsorted and duplicate amendments, including dates at effectiveness, at repeal, and after repeal. Check complete window bounds and evidence, containment at an amendment and immediately before repeal, and exclusion at and after repeal. Check dated selection, the latest-version fallback, and no windows when repeal is at or before effectiveness. Cover an open-ended timeline with no repeal.

## Verification Contract

Run the pure test file with `--noconftest` and the README fast suite with `-m "not slow and not gate5"`. Run serially with a 120-second per-test timeout and the worker's 8 GB memory limit. Deselect the known hanging measurement test and compare any other failures with the starting revision.

## Definition of Done

The pure tests pass, the fast-suite results are compared with the base, and the plan and fix are locally committed.
