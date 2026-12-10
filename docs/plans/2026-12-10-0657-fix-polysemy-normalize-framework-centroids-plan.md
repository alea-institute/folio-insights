---
title: Normalize Polysemy Framework Centroids
type: fix
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Normalize Polysemy Framework Centroids

## Goal Capsule

Polysemy reviewers see zero cosine distance, within floating-point precision, for frameworks whose axiom embeddings have the same nonzero mean. Normalize the means as described in KTD1. The worker brief governs local verification and commits. The orchestrator owns delivery as one change.

## Product Contract

### Problem Frame

`build_prototype_cluster` computes cosine distance as one minus the dot product of framework centroids. Averaging unit embeddings can shorten a vector. Two copies of the mean of `[1, 0]` and `[0, 1]` currently give a distance of `0.5`.

### Requirements

- R1. L2-normalize each nonzero framework mean before computing cross-framework distances.
- R2. Keep an exactly zero mean finite and return a distance of `1.0` in either order for pairs involving it.
- R3. Verify both cases offline with a fake encoder and unit vectors.

## Planning Contract

- KTD1. Normalize after mean pooling in `compute_cluster_centroids`, with a zero-norm guard. Keep computing the pairwise score from the dot product and keep the result in its documented range of `[0, 2]`.

## Implementation Units

### U1. Compute cosine distance between normalized means

- **Requirements** R1, R2, and R3.
- **Files** `tests/polysemy/test_prototype_cluster.py` and `src/folio_insights/polysemy/prototype_cluster.py`.
- **Approach** Patch the lazy model getter in the tests and run them before changing production code. Update the centroid and distance docstrings to describe the zero-vector case.
- **Test scenarios** Give two frameworks the same pair of orthogonal unit embeddings and check unit-length centroids and zero distance. Give another framework opposing unit embeddings and check its zero centroid and finite distance of `1.0` in both orders.

## Verification Contract

Run `tests/polysemy/test_similarity_subsumption_guard.py tests/polysemy/test_prototype_cluster.py -k 'not test_centroid_per_framework' --timeout=120` through the worker's offline `scout_py` helper before each commit. Run serially using the installed interpreter and the worktree sources. Compare unexpected failures with the base. The worker's memory cap limits verification to focused tests.

## Definition of Done

The identical-means regression fails against the original code and the focused gate passes after the fix. Record the local commits, test outcomes, and remaining verification in the untracked worker report.
