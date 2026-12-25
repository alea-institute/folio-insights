# A reviewer's decision survives every discovery run

Date: 2026-12-25

## Problem

1. A merge records only the merged task's ID. Discovery finds tasks by label, and a random ID from before IDs were stable does not follow from the label. The merged task comes back, and its units sit in two tasks.
2. If the source drops the heading of a merge's target, the run loses the target and gives its units to the nearest task. Rejected and moved tasks leak their units the same way.
3. The task page's flag chips change a value that nothing reads.
4. No test walks the whole path: discover, decide, export, change the source, and discover again.

## Approach

Three pull requests in one line, and one that stands alone.

1. **Keep the labels of a removed task** in a new table, `removed_task_labels`. Merges and deletes write it. For older merges, the last run's `discovery.json` supplies the labels before the next run replaces that file.
2. **Carry every task a reviewer shaped** through the run: rejected, moved, or the target of a merge. Such a task keeps each unit that no other heading or cluster claims. The save step does the same for tasks decided while the run was going.
3. **Test the whole path** with the real stages, the real API, both export routes, and a stub embedding model, plus random reviews and sources from fixed seeds. Fix what it finds.
4. **Filter chips** (stands alone): the API says which units are orphans or name a jurisdiction, and the page applies every chip.

## Constraints

- `review.db` gains tables only through `CREATE TABLE IF NOT EXISTS`, on writes. Reads accept a database without them.
- Without the embedding model the orphan step does nothing, so every test of these paths installs a stub.

## Verification

- Each fix has a test that fails on `master`.
- Full suite without `gate5`, `ruff`, and `mypy` on each head; browser tests and screenshots for the chips.
