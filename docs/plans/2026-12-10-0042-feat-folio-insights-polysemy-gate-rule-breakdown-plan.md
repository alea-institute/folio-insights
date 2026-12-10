---
title: Add a rule breakdown to the polysemy FP gate
type: feat
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Add a rule breakdown to the polysemy FP gate

## Goal Capsule

Give Phase 9 gate operators enough detail to trace false positives and false negatives to gold labels and detector rules. Use the outcomes from one evaluation (KTD1). The worker delivers local commits and test evidence. The orchestrator owns any publication.

## Product Contract

### Problem Frame

The gate table reports aggregate errors. The Phase 9 U6 as-built finding identifies homonyms as a substantial source of false positives, but operators cannot query the breakdown from the command output.

### Requirements

- R1. `folio-insights polysemy gate --json` emits one deterministic JSON document with the labeled cases' SHA-256, existing gate report, and sample, false-positive, and false-negative counts overall and by gold label and matched rules.
- R2. Each evaluated case contributes to one breakdown row. The row counts reconcile with the evaluation totals.
- R3. Preserve the default Rich table, Wilson bound, threshold, and human certification rules. Verify with synthetic cases and an offline detector substitute.

## Planning Contract

- KTD1. Build the JSON payload from the evaluation's `outcomes` and `report.as_dict()`. Share the existing false-negative predicate across totals and groups. Reuse the same evaluation and Click's existing `--json` convention from `src/folio_insights/rubric/cli.py`.
- KTD2. Group by gold label and the sorted set of the detector's emitted rule strings. An empty array denotes no matched rule. A multi-rule array denotes one joint group, so a case with several rules is counted once. Preserve composite rule strings as emitted. Sort rows by gold label and rule tuple.

## Implementation Units

### U1. Emit the breakdown on demand

**Requirements** R1–R3. **Dependencies** None.

**Files** `src/folio_insights/polysemy/cli.py`, `src/folio_insights/polysemy/labeled_set.py`, `tests/polysemy/test_gate_rule_breakdown.py`.

Write the tests first. Use synthetic outcomes to check grouping, ordering, and zero totals for an empty set. Inject fake verdicts at `detect_case` and invoke the Click command to verify the digest, the complete gate result, and the default table. Cover a false-positive homonym, a missed polysemy case, and correct predictions. Check that single, multiple, repeated, and absent rule strings produce the expected counts. Verify that row totals match the evaluation and that repeated JSON output is byte-for-byte identical.

## Verification Contract

Run the focused acceptance suite for `tests/polysemy/test_fp_gate.py` and `tests/polysemy/test_gate_rule_breakdown.py` with `--noconftest`. Run the README fast suite with `-m "not slow and not gate5"` before each commit using the installed interpreter and the worktree's imports. Reproduce failures on `7a237b03a`. The README documents its wall-clock SLO benchmarks separately for quiet hardware.

## Definition of Done

The optional JSON contains one row per observed group and its counts reconcile. The existing gate tests pass and the default table remains available. Local commits and verification results are recorded for the orchestrator.

## Sources

- Phase 9 U6 as-built findings in `docs/plans/2026-10-05-0308-feat-phase9-design-principles-plan.md`.
- Existing case outcomes in `src/folio_insights/polysemy/labeled_set.py`.
