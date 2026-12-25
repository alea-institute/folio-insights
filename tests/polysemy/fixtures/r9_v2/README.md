# Held-out polysemy cases (fi-2)

`holdout-v1.json` holds 140 synthetic cases: 50 homonymy, 45 polysemy, 45 univocal. `split-manifest.json` binds it, by digest, to the 82 development cases in `../labeled_set.json`.

**No detector result exists for these cases yet.** The machine that built them could not load the embedding model.

## Score them

```
folio-insights polysemy gate --holdout tests/polysemy/fixtures/r9_v2/split-manifest.json --json
```

The command needs `all-MiniLM-L6-v2` in the local model cache. It never downloads a model or calls a provider. Without the model it exits 3 and reports no figure.

## Keep them held out

1. Choose thresholds and rules on the 82 development cases only.
2. Freeze the change in a commit. Then score `master` and the change once each.
3. Add both results to `exposure` in the manifest, whichever way they went.
4. If a result shapes a further change, these cases become development data. Write a new holdout for the next claim.

Never edit, drop, or relabel a case after a score. The loader refuses changed files, thinned strata, shared terms, and statements that copy or closely restate a development one. It compares words, so a reader must still check new cases for the same idea in other words.

## Read the result

- **Homonym errors:** the figure this set exists for. The labelers agreed on 49 of the 50 and split on `h-fee`.
- **Recall:** a rule that flags nothing passes the false-positive gate, so read recall beside it. The labelers disagreed on 14 of the 45 polysemy cases (`second_label_disagreements`), so the report also gives recall without them.
- **Status:** it stays `provisional` at best until a human certifies the cases.

Separate agents wrote and labeled the cases. The manifest's `provenance` records what each one saw.
