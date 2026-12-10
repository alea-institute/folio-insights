---
title: Preserve Unicode separators in bridge NDJSON exports - Plan
type: fix
date: 2026-12-10
depth: lightweight
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Preserve Unicode separators in bridge NDJSON exports - Plan

## Goal Capsule

FOLIO Enrich exports containing Unicode line and paragraph separators load with their original text and the same record hash across JSON and NDJSON. Malformed rows identify their physical line. The worker delivers local commits for orchestrator review under the assignment and wrapper contract. If the fix already exists on `origin/master`, report the evidence and stop.

## Product Contract

### Summary

Frame proposition NDJSON on physical newlines and verify the behavior through the bridge record loader.

### Problem Frame

`parse_ndjson_text` in `src/folio_insights/bridge_ingest/record.py` uses `str.splitlines()`, which treats U+2028 and U+2029 as row boundaries even inside valid JSON strings.

### Requirements

- R1. Preserve literal U+2028 and U+2029 in proposition text and produce the same record SHA-256 as equivalent single JSON.
- R2. Accept LF and CRLF rows, including blank rows. Report the one-based physical line in malformed-record diagnostics, counting blank rows.

## Planning Contract

### Key Technical Decisions

- KTD1. Split on LF in the bridge record parser. The JSON decoder accepts the CR in CRLF as trailing whitespace, and the existing blank-row check handles empty or whitespace-only rows. Keep the change in the proposition export reader.

## Implementation Units

### U1. Verify and fix proposition row framing

- **Goal** — Satisfy R1 and R2 through `load_record`.
- **Files** — `tests/bridge_ingest/test_record_framing.py` and `src/folio_insights/bridge_ingest/record.py`.
- **Execution note** — Add and run the regression against the base parser before the change.
- **Test scenarios** — Load a synthetic export containing both literal separators with LF and CRLF framing, including a blank row. Compare the exact proposition text and hash with the equivalent JSON object. Follow a valid row containing the separators and a blank row with malformed JSON, and assert the physical line in the diagnostic.
- **Verification** — Apply KTD1 and run the new module plus the adjacent record-loader tests.

## Verification Contract

Use the installed venv with this worktree on `PYTHONPATH`. Run the targeted pytest cases serially with `--noconftest` and `--timeout=120`. Record each result and distinguish expected base failures from failures after the fix. The wrapper limits verification to focused tests.

## Definition of Done

The targeted tests pass and the diff contains the plan, regression tests, and scoped parser fix. The untracked worker report gives the commit SHAs, test counts and exit statuses, and the orchestrator handoff.
