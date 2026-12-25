---
title: Review interface keeps every edit - Plan
type: fix
date: 2026-12-25
---

# Review interface keeps every edit - Plan

## Problem

Driving the Review, Tasks, and Upload pages against the shapes the API really sends shows that reviewers lose work without a word. Decisions go to the wrong corpus, the editor closes under the cursor, a failed save looks saved, and Enter on "Keep Corpus" deletes it.

## Units

One branch per cause, each stacked on the one above, because they share files:

| Branch (`claude/drain-1225-…`) | Cause |
|---|---|
| `ui-review-corpus` | Decisions post to corpus `default`, whatever is selected |
| `ui-editor` | Any click or Enter in the editor closes it and drops the text |
| `ui-task-shape` | The Tasks page expects a tree and groups; the API sends flat lists |
| `ui-shortcuts` | Shortcuts take browser keys, dialog keys, and Tab |
| `ui-stale` | A late answer overwrites a newer one; the old corpus stays on screen |
| `ui-save-errors` | A failed save looks saved, or says nothing |
| `ui-task-units` | A group's "Approve All" sends unit IDs to the task endpoint |
| `ui-dialog-keys` | Enter always confirms, and the handler runs twice |
| `ui-phone` | Fixed pane widths leave about 60 pixels for the text |
| `ui-highlight` | Highlighted source text is black on dark blue |

## Method

- Mock the API at the network edge (`viewer/tests/e2e/mock-api.ts`), and mount the real pages in the existing fixture app.
- Write each failing browser test first, then fix.
- Run every test at desktop (1440 pixels) and phone (390 pixels) widths, and look at the screenshots.

## Out of scope

- A design change beyond what each defect needs.
- Server fixes: `approve-keeps-edit` and `bulk-approve` carry those.
