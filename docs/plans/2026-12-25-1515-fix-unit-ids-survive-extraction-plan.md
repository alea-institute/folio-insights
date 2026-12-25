---
title: Unit IDs survive a new extraction - Plan
type: fix
date: 2026-12-25
---

# Unit IDs survive a new extraction - Plan

## Problem

Each knowledge unit gets a random ID. Review decisions and task links store that ID. If a source changes by one word, or a run uses `--no-resume`, then every unit of that source gets a new ID. All its decisions and links point at nothing, and an export of approved tasks loses the units without a message. Two machines never agree on an ID either.

## Approach

Settle the IDs once, after the last stage and before the output is written (`pipeline/unit_ids.py`):

1. A carried unit keeps its ID.
2. A unit whose source and text match a unit of the previous output takes that unit's ID. Existing corpora thus keep their decisions.
3. Any other unit gets an ID derived from its source path, its text, and its position among equal texts.

References inside the run (cross-references, links, lineage details, and run metadata) move with the ID.

## Checks

- A one-word edit changes one ID.
- A full reprocess changes none.
- Two output folders give the same IDs.
- References still resolve.

## Out of scope

- Units whose text an LLM words differently on a second run. They are new units.
- Shard IRIs, which already come from content.
