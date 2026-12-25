---
title: Keep Review Decisions Across Discovery Runs - Plan
type: fix
date: 2026-12-25
execution: code
---

# Keep Review Decisions Across Discovery Runs - Plan

## Goal

Running `discover` again on the same extraction leaves `review.db` as it was. Running it on a changed extraction updates machine-owned rows and keeps every reviewer decision.

## Problem

Task IDs were random, so a second run matched nothing it had stored. Reproduced on one three-heading corpus, after a reviewer approved one task, rejected one, and edited one:

| Reviewer's decision | After the second run |
|---|---|
| Approve | The approved task has 0 units, and an unreviewed twin holds them |
| Reject | An unreviewed twin is back in the queue |
| Edit a label | The machine's label is overwritten, and a twin appears |
| Merge or delete | The task comes back |
| Move | An unreviewed twin appears in the old place |
| Resolve a contradiction | An unresolved twin appears |

Each further run adds one more set.

## Requirements

- R1. A task's ID depends only on the corpus and its label, so it is the same on every run and machine.
- R2. A stored task keeps its ID, including a random one from before this change. It is matched by the label the machine gave it.
- R3. Approved and edited tasks are never changed. They receive the units found under their label.
- R4. Rejected tasks stay rejected. Deleted tasks stay deleted. A merged task's units go to the task it was merged into. A moved task stays where the reviewer put it.
- R5. Tasks nobody reviewed or moved that a run no longer finds are removed, with their links and unresolved contradictions, unless a kept task sits below them.

## Decisions

- KTD1. **Derive the ID from the label**, because the stage already keeps one task per label. Rejected: the heading path, which changes when a chapter is renamed.
- KTD2. **Read deletes and merges from `hierarchy_edits`**, which already records them. Rejected: a tombstone table, which needs a migration.
- KTD3. **Clean up in `persist_discovery`'s transaction.** Rejected: a separate command, which nobody would run.
- KTD4. **Keep unresolved contradictions whose task and units remain**, even when a run does not find them again. The check is skipped when its model is unavailable, so absence proves nothing.

## Known limits

- A merge recorded before this change names a random ID, so that task returns once.
- An edited label that an earlier run already wrote over the machine's label cannot be matched, so that task gets a twin once.
