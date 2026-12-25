---
title: Settle Stopped Jobs Without Losing a Cancel or a Key - Plan
type: fix
date: 2026-12-25
execution: code
---

# Settle Stopped Jobs Without Losing a Cancel or a Key - Plan

## Goal

A job the user cancelled ends as `cancelled` however its run stops, and a run that lost its lease never deletes the key the user supplied for the next run.

## Problem

- #95 taught lease recovery to honour a pending cancellation. Two sibling transitions still drop it:
  - `fail()` re-queues the job behind its back-off, or reports `failed`.
  - `pause()` parks it as `needs_credentials` or `budget_exhausted`. No worker picks it up again, and its corpus refuses new jobs until the pause expires (one day by default).
- `JobWorker.run_lease` drops the job's in-memory key by job ID. If the lease lapsed and the user re-supplied a key to the same process, the old run deletes the new key. The next run then pauses for a key again.

## Requirements

- R1. `fail()` and `pause()` settle a cancel-pending job as `cancelled`, in the transaction that reads the flag. The original failure or pause reason stays in `error`.
- R2. `complete()` still succeeds: its output is already written.
- R3. A run that no longer owns its lease changes nothing (existing contract).
- R4. A run drops only its own key handle.

## Decisions

- KTD1. **Cancellation wins over every other stop, including a permanent failure.** This matches #95, which puts it ahead of the attempt cap. Rejected: keep `failed` for permanent errors. The same request would then end differently depending on timing.
- KTD2. **One transaction for the flag check and the write.** Rejected: check first, then call `_finish`. A cancel that lands between the two is lost.
- KTD3. **Use the existing `SecretStore.discard_if`.** Rejected: skip the discard when the lease is lost, which leaves the old handle in memory.

## Units

- U1. `src/folio_insights/jobs/queue.py`: `fail`, `pause`, and a shared `_cancel_stopped`.
- U2. `src/folio_insights/jobs/worker.py`: handle-scoped discards in `run_lease`.

## Tests

- `tests/jobs/test_queue.py`: failure with retries left, on the last attempt, and permanent; both pauses; completion; a lost lease.
- `tests/jobs/test_worker.py`: a lapsed run that returns, reaches a boundary, hits an auth error, or hits the cap, after a key was re-supplied.
