---
title: Write Corpus Files Whole or Not at All - Plan
type: fix
date: 2026-12-25
execution: code
---

# Write Corpus Files Whole or Not at All - Plan

## Goal

A stopped process, a full disk, or a rejected upload leaves every corpus file as it was.

## Problem

- Extraction, discovery, and the corpus manifest open their output for writing in place. A stop mid-write leaves truncated JSON.
- A truncated manifest then raises in ingestion, so every later run of that corpus fails.
- Uploads overwrite the good source in place. A ZIP with a late bad entry returns 400 after earlier entries have already replaced sources. A damaged archive returns 500.
- A multi-file upload with a bad filename returns 400 after it stored the files ahead of it.

## Requirements

- R1. Each output file holds its old content or its new content, never a part, and no temporary file stays after an error.
- R2. Written files keep ordinary permissions, since the API and worker may run as different users.
- R3. An unreadable manifest logs a warning and every source is processed.
- R4. A request rejected with 400 changes no source. A damaged or encrypted archive is a 400.

## Decisions

- KTD1. **One context manager, `atomic_write.replacing`**: sibling temporary file, fsync, rename. Rejected: reuse `proposals.destinations.write_json_atomic`. It sorts keys, which would reorder `extraction.json`, and creates private files.
- KTD2. **Check the whole archive, then extract.** Rejected: extract to a staging directory and move. That needs a second copy of every source on disk.
- KTD3. **Leave the two checkpoint writers alone.** They are already atomic; folding them in is cleanup.

## Units

- U1. `src/folio_insights/atomic_write.py`.
- U2. `quality/output_formatter.py`, `pipeline/discovery/orchestrator.py`, `services/corpus_registry.py`.
- U3. `api/routes/upload.py`.

## Tests

- `tests/pipeline/test_output_survives_interruption.py`: a stop during each file's write, unreadable manifests, permissions.
- `tests/test_upload_api.py`: rejected archives, a bad filename beside a good one, a full disk.

## Known limits

- Each file is atomic; the set is not. A stop between two files leaves new extraction beside old review data until the next run. The manifest is written last, so that run processes the sources again.
- A process killed outright can leave a hidden `.tmp` file. Ingestion ignores that suffix.
