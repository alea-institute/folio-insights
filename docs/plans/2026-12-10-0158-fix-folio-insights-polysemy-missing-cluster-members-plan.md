---
title: Report Missing Polysemy Cluster Members - Plan
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Report Missing Polysemy Cluster Members - Plan

## Goal Capsule

Callers can tell whether an empty Phase 9 U6 candidate result came from complete shard input.
Deliver one adapter change with its regression coverage on the assigned branch. The worker brief governs scope and verification, and the orchestrator owns any publication.

## Product Contract

### Problem Frame

The adapter silently skips cluster member IRIs that are absent from the supplied shard iterable. An empty candidate list can therefore conceal incomplete evidence.

### Requirements

- R1. Report the unique missing shard IRIs from the requested axes in lexical order.
- R2. Keep emitting candidates supported by the available registered shards.
- R3. Keep present shards with unregistered frameworks in the existing framework diagnostic and explain both diagnostics in the adapter's API documentation.

## Planning Contract

- KTD1. Append `missing_members` as an empty-by-default list on `CandidateSet` so existing positional construction remains valid and each result owns its list.
- KTD2. Collect absent IRIs in a set at the member lookup, after the axis filter. Sort once when constructing the result.

An empty `missing_members` list describes completeness relative to the supplied clusters and selected axes. This change concerns the candidate adapter in the [Phase 9 U6 plan](2026-10-20-feat-phase9-u6-polysemy-plan.md).

## Implementation Units

### U1. Surface missing shard evidence

- **Requirements** R1–R3. Follow KTD1 and KTD2.
- **Files** `src/folio_insights/polysemy/candidates.py` and `tests/polysemy/test_candidates.py`.
- **Approach** Add the regression tests first, using the existing synthetic shard factory with explicit `ClusterSet` and `ShardCluster` fixtures. Document the result fields where callers receive them.
- **Test scenarios** Supply missing IRIs in reverse lexical order, repeat one across doctrinal clusters, and place another IRI on the source axis. Request doctrinal clusters and check their exact missing IRIs, then select the source axis and check its diagnostic. Verify that registered shards still yield a cross-framework candidate and a present shard with an unknown framework appears in the existing diagnostic. Compare a complete single-framework input to one with a missing member, both with empty candidate lists.
- **Verification** Observe the new assertions fail before implementing the field, then pass the scoped adapter gate.

## Verification Contract

Run the scoped test file with `-k 'not runs_through_the_detector'` and the README fast suite with `-m 'not slow and not gate5'` in the installed environment. Use serial pytest with `--timeout=120`, the 8 GB memory cap, and the required measurement-test deselection. Compare any suite failures against the scouted base and record the commands and counts.

## Definition of Done

The focused regressions pass, the fast suite outcomes are verified against the base where needed, and the branch contains the plan and implementation with an untracked worker report. Remove temporary worktree test artifacts.
