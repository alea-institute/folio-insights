# Orphan units: show them, and keep a deleted task's units unassigned

Date: 2026-12-25

## Problem

Discovery gives a unit that no heading or cluster claims (an orphan unit) to the nearest task by embedding.

1. The API always answers `"has_orphans": false`, so the task tree never marks a task that holds such units.
2. Deleting a task erases its links. The next run no longer knows which orphan units the task held, and moves them to the next nearest task, which a reviewer may have approved.

## Approach

Two pull requests, stacked in this order.

1. **Record why a link exists.**
   - `task_unit_links.assignment_source` exists and always reads `discovery`. Discovery writes `orphan` for a link that rests on nearness alone, and `discovery` again once a heading or cluster claims the unit.
   - The hierarchy stage lists the orphan units of decided tasks too, so approving a task does not hide them.
   - The tree and task endpoints read the flag from the links.
2. **Record what a delete unlinked.**
   - A new table `deleted_task_units` holds each unit a task had when a reviewer deleted it, also when the delete lands during a run.
   - The next run reads the table and leaves those units unassigned, unless a heading or cluster claims them.

## Constraints

- No migration step: the column exists, and `CREATE TABLE IF NOT EXISTS` runs on every writable open. Read paths accept a database without the table.
- Without the embedding model the orphan step assigns nothing. Every test of these paths needs a stub model.

## Verification

- Tests that fail first, with a stub model, through the API and the discovery run.
- Full suite without `gate5`, `ruff`, and `mypy` on each head.
- The task tree in Chromium at desktop and phone widths, against the real API.
