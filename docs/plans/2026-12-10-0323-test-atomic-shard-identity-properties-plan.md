---
title: Atomic Shard Identity Properties - Plan
type: test
date: 2026-12-10
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Atomic Shard Identity Properties - Plan

## Goal Capsule

Give maintainers regression coverage for stable atomic shard identities across equivalent inputs and for distinct identities when source evidence changes.

Extend the local minting determinism suite with generated cases (KTD1). The worker makes local commits on the assigned branch after testing. The orchestrator owns delivery. If the upstream base already contains the coverage, stop and report the evidence.

## Product Contract

### Problem Frame

At `b1bd5bf`, the sole Hypothesis test in `tests/shards/test_minting_determinism.py` exercises the legacy minter. The atomic-v1 implementation has directed examples for a small set of inputs.

### Requirements

- R1. Generate valid offsets, snapshot SHA-256 digests, and Unicode source spans using local inputs.
- R2. Assert invariance for NFC-equivalent proposition text and normalized source URI forms.
- R3. Assert that exact span edits and individual offset changes affect atomic identity. Verify digest shape and the IRI suffix.
- R4. Preserve the existing legacy vectors and the persisted identity recipe.

## Planning Contract

### Key Technical Decisions

- KTD1. Use paired inputs in Hypothesis so each comparison changes a known part of the identity. Generate valid ranges by construction, derive digest strings from 32 bytes, and include characters with distinct NFC and NFD forms so normalization comparisons exercise a real difference.

## Implementation Units

### U1. Exercise atomic-v1 identity with generated inputs

**Goal and requirements**

Cover the two public minting functions together and check the proposition key directly where relevant (R1–R4).

**Files**

`tests/shards/test_minting_determinism.py`. Follow the existing Hypothesis settings and treat `src/folio_insights/shards/minting.py` as the contract.

**Test scenarios**

- Compare distinct canonical forms of proposition text at fixed offsets and digest. Compare equivalent URI forms with the key and source span held fixed.
- Hold the URI and key fixed while varying one verbatim span detail at a time. Exercise whitespace, line endings, and canonical Unicode spelling.
- Change the start, end, or snapshot digest individually. Verify that each valid change affects the proposition key and the minted identity.
- Match the returned IRI to the shard prefix and the first 32 hexadecimal characters of the full digest.

## Verification Contract

Add the characterization tests first. Run the focused module, then run the README's fast gate before each commit using the installed interpreter.

```bash
SCOUT_REPOS="${SCOUT_REPOS:-$HOME/Coding Projects}"
PYTHONPATH=src:. "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/shards/test_minting_determinism.py
PYTHONPATH=src:. "$SCOUT_REPOS/folio-insights/.venv/bin/python" -m pytest -q -p no:cacheprovider -m 'not slow and not gate5'
```

## Definition of Done

The atomic properties and existing vectors pass together. The diff contains this plan and the test additions. Record broader gate results and offline limitations in the worker report.
