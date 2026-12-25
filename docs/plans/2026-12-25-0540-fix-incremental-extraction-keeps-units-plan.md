---
title: Keep Unchanged Sources' Units Across Extraction Runs - Plan
type: fix
date: 2026-12-25
execution: code
---

# Keep Unchanged Sources' Units Across Extraction Runs - Plan

## Goal

After any successful extraction, `extraction.json` describes every current source, and units from unchanged sources keep their IDs, so review decisions stay attached.

## Problem

Ingestion skips sources recorded in the corpus manifest, but the run then writes its output and manifest from the new sources alone. Reproduced on `master`:

| Step | Units in `extraction.json` |
|---|---|
| Process `a` | `a` |
| Add `b`, process | `b` (`a` is lost) |
| Process again, nothing changed | `a` (`b` is lost) |

Two checkpoint defects sit on the same path in CLI runs:

- A finished run leaves its checkpoints behind, so the next `extract` replays them and ignores new files.
- A fresh run that crashes leaves an older run's later checkpoints. The next resume jumps to them and writes the oldest output.

## Requirements

- R1. New or changed sources are processed. Unchanged sources' units and documents carry forward from the previous output, with the same IDs.
- R2. Units of a source that is gone, or that changed, do not carry forward.
- R3. When nothing changed, the output files are not rewritten and the run reports the existing units.
- R4. When the previous output is missing, unreadable or from the other extraction mode, every source is processed.
- R5. `--no-resume` and the API's `force` process everything.
- R6. The merged run summary never claims more than each contributing run proved.
- R7. A stage that executes invalidates every later checkpoint. A finished run clears the corpus's default checkpoints. Discovery follows the same rule.

## Decisions

- KTD1. **Carry units forward.** The manifest's docstring and the API's `force` flag both promise incremental runs. Rejected: reprocess every source when any changes. Unit IDs are random, so that would orphan review decisions and spend the user's key again.
- KTD2. **Merge just before deduplication.** A duplicate across old and new sources is still caught, and earlier stages never see carried units. Carried units come first, so an exact tie keeps the reviewed ID. Rejected: merge while writing, which skips deduplication.
- KTD3. **Merge run evidence conservatively.** `carried_iris_rejected` (the B9 check the minter trusts) survives only if both runs recorded it, `judge_enabled` is true only if both runs judged, and LLM routes are the union. Rejected: keep the newest summary, which would vouch for units that run never saw.
- KTD4. **Clear finished CLI checkpoints**, as queued jobs already do. Rejected: fingerprint sources inside each checkpoint. The manifest already detects changes.
- KTD5. **Record which sources deduplication folded together** (`summary.absorbed_sources`). Legacy deduplication can fold source `b`'s rule into source `a`'s unit. When `a` goes, `b` is processed again so its rule survives. Rejected: reprocess everything whenever a merged unit goes. That is the fallback only for output written before this change.
- KTD6. **Carry units inside the job's checkpoints.** Rejected: re-read `extraction.json` at the merge, which could differ by the time a retry reaches it.

## Units

- U1. `src/folio_insights/pipeline/carry_forward.py`: read the previous output and merge evidence.
- U2. `pipeline/stages/ingestion.py`: split sources into carried and new.
- U3. `pipeline/orchestrator.py`: merge before deduplication, stop early when unchanged, checkpoint rules.
- U4. `pipeline/discovery/orchestrator.py`: checkpoint rules.

## Tests

`tests/pipeline/test_incremental_extraction.py` covers R1-R7 with real ingestion of synthetic XML, plus a run through all seven real stages.

## Known limits

- A source that fails to ingest is not recorded, so each run retries it. Its earlier units, if any, are dropped because its content changed.
- Checkpoints left by a run that finished before this change are replayed once more, then cleared.
- If a new source repeats a carried rule with higher confidence, deduplication keeps the new unit, so the older ID goes.
- `llm.cost` describes the latest run only. The usage ledger holds cumulative spend.
- A finished `discover` no longer replays its own checkpoints, so running it again calls the model again.
