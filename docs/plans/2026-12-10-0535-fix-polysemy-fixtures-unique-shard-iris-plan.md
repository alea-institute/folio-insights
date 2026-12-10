---
title: Reject Duplicate Polysemy Fixture Shard IRIs
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Reject Duplicate Polysemy Fixture Shard IRIs

## Goal Capsule

Fixture authors can identify the two files that claim the same shard IRI before the detector receives RDF.
Deliver the plan and one focused fix on the assigned branch. The worker brief governs verification and the orchestrator owns publication.

## Product Contract

### Problem Frame

The consideration fixture loader validates each JSON file independently. The RDF emitter uses the IRI as the subject, so conflicting fixtures can contribute metadata to the same RDF subject.

### Requirements

- R1. Reject a repeated shard IRI within a single directory load and report the IRI and both source filenames.
- R2. Preserve filename ordering for unique shards and keep the committed fixture smoke tests passing.

## Planning Contract

- KTD1. Track each validated shard's exact IRI and its first filename inside the sorted loop in `load_consideration_fixtures`. Raise `ValueError` on a repeat before the loader returns any shards. The loader is the boundary that knows both filenames.

## Implementation Units

### U1. Reject duplicate fixtures at load time

- **Requirements** R1 and R2.
- **Files** `src/folio_insights/polysemy/fixture_loader.py` and `tests/polysemy/test_fixture_loader.py`.
- **Approach** Write the tests first and confirm the duplicate regression fails before adding the loader check. Document the duplicate error in the loader docstring.
- **Test scenarios** Write two valid temporary files with the same IRI and different metadata. Assert `ValueError` identifies the IRI and both filenames. Create unique fixtures in reverse filename order with IRIs that would sort differently, then assert the returned order matches the filenames.

## Verification Contract

Run `tests/polysemy/test_fixture_loader.py` with the installed interpreter, the worktree's `src` on `PYTHONPATH`, and serial pytest with `--timeout=120`. Run the focused gate before each commit and compare unexpected failures with the base. The loader test file includes the committed corpus and Turtle emission smoke tests.

## Definition of Done

The duplicate test fails on the original loader and passes with the fix. The ordering control and committed-fixture smoke tests pass. Record the local commits and test evidence in the untracked worker report.
