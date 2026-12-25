# Handoff: cloud drain, folio-insights (2026-12-25)

Public path: `docs/handoffs/2026-12-25-drain-cloud-folio-insights.md`. There is no private companion.

## State

Nothing is merged. Nine code pull requests are open against `master` (`2beda90`), and all nine merge together without a conflict. The combined tree gives 4,574 passed and no failure that `master` lacks.

| PR | What it fixes |
|---|---|
| #100 | An ordinary `pytest` could publish images through Gate 5. It now needs `GATE5_REQUIRED=1`. |
| #101 | A cancelled job was re-queued or parked, and a stale run deleted a re-supplied key. |
| #102 | An unclassified source with a repeal or overruling date counted as current law forever. |
| #103 | Adding a file to a corpus dropped every earlier unit from its output. |
| #104 | One unstorable legacy job file aborted the whole import. |
| #105 | Stops and rejected uploads left truncated or half-replaced corpus files. |
| #106 | A running job brought a deleted corpus back. |
| #107 | Adds 140 held-out polysemy cases and an offline report. No detector rule changed. |
| #108 | A refused or replayed `force` request cleared the corpus manifest. |

## Constraints found here

- **No embedding model:** `all-MiniLM-L6-v2` was not cached and its host was blocked. 60 tests fail and 3 error on untouched `master` for this reason, a missing folio-enrich checkout, or missing judge CLIs.
- **No CI for these PRs:** the only workflow covers the viewer. Each PR records its own local run.
- **Gate 5 publishes.** Run the suite with `-m "not gate5"` until #100 merges.

## Next step

1. Merge #100 first, then the rest. #103 changes the most behaviour, so review it closely.
2. On a machine with the model cached, score the held-out cases once on `master` and once on #99, and record both in the manifest's `exposure` list:

   ```
   folio-insights polysemy gate --holdout tests/polysemy/fixtures/r9_v2/split-manifest.json --json
   ```

3. Decide #99 on that result. It corrects a real scoring error: two frameworks with identical text score 0.5 apart on `master`. But for the same thresholds it can only remove flags, never add them, and `master` already finds just 4 of 29 true cases. Merge it with recalibrated thresholds, not alone.

## Not reached

- **fi-2 U2:** the new Rule 3 policy. It needs development measurements, so it needs the model.
- **Corpus status:** the corpus list still reads its processing status from the pre-queue job files, so a running or failed job does not show there.
- **`bench/corpus04.py`:** still reports cluster validation as unavailable (carried from 2026-10-20).
- **Discovery model calls:** once #103 merges, running `discover` twice calls the model twice.
