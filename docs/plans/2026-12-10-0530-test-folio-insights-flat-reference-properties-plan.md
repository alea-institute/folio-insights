---
title: Flat Proposition Reference Properties
type: test
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Flat Proposition Reference Properties

## Goal Capsule

Give maintainers regression coverage for stable proposition references and predictable tree order as corpus history changes. Use generated in-memory cases (KTD1–KTD2). The worker commits locally on the assigned branch. The orchestrator owns review and delivery. Stop if the coverage already exists on upstream master.

## Product Contract

### Summary

Exercise flat navigation across permutations of shard entries and revisions, then verify the constructor rejects conflicting inputs.

### Problem Frame

Commit `b08525b` switched navigation to immutable shard IRIs. The directed tests cover a specific cycle and specific input errors. They leave ordering ties, input permutations, and varied history untested.

### Requirements

- R1. Round-trip each generated shard IRI through `path_of` and `iri_of`.
- R2. Return flat tree rows in ascending first-position order, breaking ties by IRI.
- R3. Preserve references and tree order when entry order, legacy relationships, revision metadata, and revision order change.
- R4. Reject duplicate entries and revision histories whose earliest position for an IRI conflicts with its entry.

### Scope Boundaries

The path-ID slice of fi-5 covers `tests/revision/test_tractarian.py`. Atomic shard minting has its own coverage.

## Planning Contract

### Key Technical Decisions

- KTD1. Generate bounded lists of distinct shard IRIs and guarantee both tied and distinct positions. Compute expected order from the generated positions and IRIs. Use the existing synthetic shard factory and disable the Hypothesis database for the new properties.
- KTD2. Compare equivalent indexes with paired histories that keep first positions fixed while changing legacy relations and later revisions. Build invalid inputs with one deliberate conflict so each rejection identifies its cause.

## Implementation Units

### U1. Characterize the flat navigation contract

**Goal and requirements**

Cover stable identity, ordering, and constructor validation (R1–R4).

**Files**

`tests/revision/test_tractarian.py`

**Approach**

Add the characterization tests first. Use the in-memory constructor in `src/folio_insights/revision/tractarian.py` and follow the local Hypothesis patterns in `tests/revision/test_get_shard_at_properties.py`.

**Test scenarios**

- Check IRI round-trips and flat root and tree output with tied positions, distinct positions, and permuted entries (R1–R2).
- Compare histories containing a cycle and a missing parent with histories containing no legacy relationships. Vary later revision metadata and shuffle the revision input (R3).
- Add an earlier revision for a selected IRI while retaining its matching revision. Expect a history mismatch (R4).
- Repeat a selected IRI at the same or a different position. Expect a duplicate-entry error (R4).

## Verification Contract

Run the focused acceptance and README fast suite offline using the main checkout's interpreter and the assigned worktree on the import path. Run the fast suite before the commit. Compare any failures with the pinned base.

```bash
scout_pytest "$SCOUT_REPOS/folio-insights/.venv/bin/python" tests/revision/test_tractarian.py -k 'not context and not cli'
PYTHONPATH=src:. "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider -m 'not slow and not gate5'
```

If the scout wrapper is unavailable, use the same interpreter and selection directly.

```bash
PYTHONPATH=src:. "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/revision/test_tractarian.py -k 'not context and not cli'
```

## Definition of Done

The generated cases and directed in-memory tests pass together. The commit contains this plan and the test additions. Record the full gate results, base comparison, and any pending host checks in the untracked worker report.
