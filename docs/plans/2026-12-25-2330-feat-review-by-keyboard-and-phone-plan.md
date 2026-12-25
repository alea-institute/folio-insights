# Review by keyboard alone and on a phone

Date: 2026-12-25

## Problem

1. Nothing can be undone. A wrong key approves, rejects, or approves in bulk for good; the API cannot even return a unit to "unreviewed".
2. On the tasks page, `E`, `M`, and `G` do nothing or only announce a mode that no code follows. Merge, move, and label edits do not exist on screen.
3. On a phone, no control approves or rejects a task. Only keys do.

## Approach

Two pull requests in one line.

1. **Undo.** Each decision route stores the rows it changed, before and after, in `undo_log`, inside the decision's own transaction, and returns an `undo_id`. `POST /corpus/{id}/undo/{undo_id}` puts the old rows back, but only if nothing changed them since. The page shows the last action with an Undo button; `Z` and `Ctrl+Z` do the same.
2. **Task actions.** The task's header gets Approve, Reject, Edit, Merge, and Move, each with its key. Merge and Move open one dialog with a search field and a list.

## Constraints

- A server that requires signed decisions refuses an unsigned undo, as it refuses any unsigned change.
- A used signature stays used. The undo log keeps the undone rows, so the record of a signed act survives.
- Discovery treats an undone merge as if it never happened.

## Verification

- API tests for each kind of action, for a change made in between, and for a run after an undone merge.
- Browser tests that use only the keyboard, and the same path by touch at 390 pixels.
