---
title: Honor Cancellation After a Job Lease Expires - Plan
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Honor Cancellation After a Job Lease Expires - Plan

## Goal Capsule

**Objective** A job the user cancels while its worker is down reaches `cancelled` when the next sweep reclaims its expired lease.

**Means** Extend the existing SQLite reclamation transaction (KTD1).

The task defines the worker scope. Finish with one local implementation commit and a worker report for the orchestrator. Stop if upstream already implements the behavior.

## Product Contract

### Summary

Honor pending cancellation during expired lease recovery, including jobs with retries left and jobs on their final attempt.

### Problem Frame

A cancellation request flags a running job for its next stage boundary. If the worker dies before that boundary, lease recovery can requeue the job, pause it for credentials, or mark it failed despite the request.

### Requirements

- R1. Reclamation settles a cancellation-pending expired lease as `cancelled` and clears its lease owner, token, and expiry in the same transaction as the finish timestamp and queue event.
- R2. Repeat sweeps leave a settled cancellation alone. The first lease cannot write late and another worker cannot lease the cancelled job.
- R3. Uncancelled expired leases follow their existing recovery paths.

## Planning Contract

### Key Technical Decisions

- KTD1. **Decide cancellation first.** In `SQLiteJobQueue.reclaim_expired()`, check the flag under the current write lock before the attempt cap and credential checks. Reuse the shared row update and event insertion so the cancellation commits together with its event. Use the queue's terminal states to determine which outcomes get a finish timestamp.

## Implementation Units

### U1. Finalize cancelled leases during reclamation

- **Goal** Apply R1–R3 through the existing recovery sweep.
- **Files** `src/folio_insights/jobs/queue.py` and `tests/jobs/test_queue.py`.
- **Approach** Add regression cases with the existing fake clock and observe their failures before editing the queue.
- **Test scenarios** Reclaim pending cancellations with attempts left, at the cap, and on a credential-bound lease. Check the row, one cancellation event, repeated reclamation, rejection of stale writes, and lease selection for a second worker. Include an uncancelled job in the same sweep and verify a new lease can complete it.
- **Verification** Run the queue regressions and the focused gate below.

## Verification Contract

Run tests serially with the installed development Python, the worktree's `src` on `PYTHONPATH`, and `--timeout=120 --deselect=tests/measurement/test_runs.py::test_cancelled_claude_retries_failed_batch_and_input_change_forks`. Use `tests/jobs/test_queue.py` for the test-first proof. Run that file and nearby worker and paused-expiry tests before committing. Compare any failures beyond the expected regressions against the pre-change revision.

## Definition of Done

The new tests reproduce the faulty transition before the fix and pass after it. Focused verification and any base failures are recorded with exact commands. The local commit contains only the plan, queue fix, and queue tests.
