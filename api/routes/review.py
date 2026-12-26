"""Review workflow endpoints: approve, reject, edit, bulk-approve, stats.

Proposed-class decisions are the exception to review.db: they live in the
append-only proposal ledger of the corpus storage root, which these routes
write through ``ProposalStore.record_decisions`` and read from the folded
registry (``api/services/proposals.py``). The review.db table
``proposed_class_decisions`` is read-only legacy; its rows reach the ledger
only through ``scripts/apply_approvals.py import-legacy``.

Signed decisions (drain plan U9, R16, KTD11). Every decision route accepts an optional
``signature`` object in its body: a signed decision (``folio-insights proposals
sign-decision``) verified before anything is stored (``api/services/decision_signatures.py``).
Unit decisions record ``signer_did``, ``signature_verified``, ``signer_registered`` and the
authenticated operator in ``review.db``; proposed-class decisions record them in the
proposal ledger. ``signature_verified`` means the signature is valid for its did:key;
``signer_registered`` that the signers file listed the DID (false without one).
The signed body must describe the request exactly:

* ``POST /units/{unit_id}/review``: kind ``unit_review``, target the unit ID, verdict the
  status, rationale the note, detail ``{"edited_text": ...}`` when given;
* ``POST /units/bulk-approve``: kind ``unit_bulk_approve``, target ``"*"``, verdict
  ``approved``, detail ``{"unit_ids": [...]}`` (the exact list, in request order) or,
  for a threshold, ``{"confidence_min": x, "selection_sha256": d}`` where ``d`` is
  ``signed_decisions.selection_digest`` of the IDs of the units at or above ``x`` (what
  ``GET /units`` lists). The server computes the digest of the units it would approve at
  request time; a different selection answers 409 and records nothing. Units in the
  selection that already have a decision keep it, and ``unit_ids`` lists the others;
* ``POST /review/reset``: kind ``unit_review_reset``, target ``"*"``, verdict ``reset``;
* ``POST /proposed-classes/{label}/review``: kind ``proposed_class``, target the
  proposal ID, verdict the status, rationale the note, detail ``{"merge_into": ...}`` for
  a merge.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from api.auth import WRITE_GUARD
from api.services import decision_signatures as signing
from api.services import proposals as proposal_svc
from api.services import undo as undo_svc
from folio_insights.persistence.review_db import present_signature_columns
from folio_insights.services.earlier_decisions import (
    DECISIONS_SQL,
    decisions_on_gone_units,
    earlier_decisions,
)
from folio_insights.proposals.signed_decisions import (
    CORPUS_WIDE_TARGET,
    KIND_UNIT_BULK_APPROVE,
    KIND_UNIT_REVIEW,
    KIND_UNIT_REVIEW_RESET,
    SELECTION_DIGEST_KEY,
    ExpectedDecision,
    selection_digest,
)

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=WRITE_GUARD)


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------

class ReviewRequest(BaseModel):
    status: str  # "approved" | "rejected" | "edited"
    edited_text: str | None = None
    note: str | None = None
    signature: dict[str, Any] | None = None  # optional signed decision (module docstring)


class BulkApproveRequest(BaseModel):
    unit_ids: list[str] | None = None
    confidence_min: float | None = None
    signature: dict[str, Any] | None = None  # optional signed decision (module docstring)


class ResetRequest(BaseModel):
    """Optional body of ``POST /review/reset``: only a signed decision."""

    model_config = ConfigDict(extra="forbid")

    signature: dict[str, Any] | None = None


class ProposedClassReviewRequest(BaseModel):
    """A decision on one proposed class. The reviewer is server configuration, so a
    body that names ``decided_by`` (or any other extra field) is refused."""

    model_config = ConfigDict(extra="forbid")

    # "approve"/"approved", "reject"/"rejected", "merge"/"merged" (with merge_into),
    # or "needs_work".
    status: str
    note: str | None = None
    merge_into: str | None = None  # the surviving proposal ID of a merge
    op_id: str | None = None  # client idempotency key; a retry with it replays
    signature: dict[str, Any] | None = None  # optional signed decision (module docstring)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _get_review_status(
    db, unit_id: str, *, signed_columns: tuple[str, ...] | None = None
) -> dict[str, Any] | None:
    """Fetch review decision row for a unit. Only the signed-decision columns the database
    already has are read (``present_signature_columns``; reading never migrates)."""
    if signed_columns is None:
        signed_columns = await present_signature_columns(db, "review_decisions")
    selected = [c for c in signing.VIEW_COLUMNS if c in signed_columns]
    extra = "".join(f", {c}" for c in selected)
    cursor = await db.execute(
        "SELECT unit_id, status, edited_text, reviewer_note, reviewed_at" + extra
        + " FROM review_decisions WHERE unit_id = ?",
        (unit_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    review = {
        "unit_id": row[0],
        "status": row[1],
        "edited_text": row[2],
        "reviewer_note": row[3],
        "reviewed_at": row[4],
    }
    review.update(signing.authorship_view(dict(zip(selected, row[5:])), tuple(selected)))
    return review


#: Corpus -> the units and the decisions on gone units its earlier decisions were found from,
#: and those decisions. Both change rarely, and finding them reads every unit.
_earlier: dict[str, tuple[list, list, dict[str, dict[str, Any]]]] = {}


async def attach_earlier_decisions(
    db, corpus: str, all_units: list[dict[str, Any]], shown: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Give each undecided unit in ``shown`` its ``earlier_decision``: the one made before the
    source changed its text, or ``None``. Nothing is decided by it."""
    cursor = await db.execute(DECISIONS_SQL, (corpus,))
    gone = decisions_on_gone_units(all_units, await cursor.fetchall())
    cached = _earlier.get(corpus)
    if cached is None or cached[0] is not all_units or cached[1] != gone:
        found = await asyncio.to_thread(earlier_decisions, all_units, gone)
        cached = _earlier[corpus] = (all_units, gone, found)
    for unit in shown:
        undecided = unit["review_status"] == "unreviewed"
        unit["earlier_decision"] = cached[2].get(unit["id"]) if undecided else None
    return shown


def _merge_review(unit: dict[str, Any], review: dict[str, Any] | None) -> dict[str, Any]:
    """Merge review decision into unit dict."""
    result = dict(unit)
    if review:
        result["review_status"] = review["status"]
        result["edited_text"] = review.get("edited_text")
        result["reviewer_note"] = review.get("reviewer_note", "")
        result["reviewed_at"] = review.get("reviewed_at")
    else:
        result["review_status"] = "unreviewed"
        result["edited_text"] = None
        result["reviewer_note"] = ""
        result["reviewed_at"] = None
    review = review or {}
    # Who authored the decision (a verified signer) and who submitted it (the operator).
    result["decided_by"] = review.get("decided_by")
    result["signer_did"] = review.get("signer_did")
    result["signature_verified"] = bool(review.get("signature_verified", False))
    result["signer_registered"] = bool(review.get("signer_registered", False))
    result["operator"] = review.get("operator")
    return result


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/units")
async def list_units(
    corpus: str = Query("default"),
    concept_iri: str | None = Query(None),
    confidence: str | None = Query(None),
) -> list[dict[str, Any]]:
    """Return knowledge units, optionally filtered by concept IRI and confidence band."""
    from api.main import get_db_for_corpus, get_extraction_data

    data = get_extraction_data(corpus)
    units = all_units = data.get("units", [])

    # Filter by concept IRI (with special virtual IRIs)
    if concept_iri:
        if concept_iri == "__all__":
            pass  # Return all units - no filtering
        elif concept_iri == "__untagged__":
            units = [
                u for u in units
                if not u.get("folio_tags")
            ]
        else:
            units = [
                u for u in units
                if any(t["iri"] == concept_iri for t in u.get("folio_tags", []))
            ]

    # Filter by confidence band
    if confidence:
        if confidence == "high":
            units = [u for u in units if u.get("confidence", 0) >= 0.8]
        elif confidence == "medium":
            units = [u for u in units if 0.5 <= u.get("confidence", 0) < 0.8]
        elif confidence == "low":
            units = [u for u in units if u.get("confidence", 0) < 0.5]

    # Merge review status from SQLite
    db = await get_db_for_corpus(corpus)
    try:
        signed_columns = await present_signature_columns(db, "review_decisions")
        results = []
        for unit in units:
            review = await _get_review_status(db, unit["id"], signed_columns=signed_columns)
            results.append(_merge_review(unit, review))
        return await attach_earlier_decisions(db, corpus, all_units, results)
    finally:
        await db.close()


@router.post("/units/{unit_id}/review")
async def review_unit(
    unit_id: str,
    body: ReviewRequest,
    request: Request,
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """Submit a review decision for a knowledge unit (optionally signed)."""
    from api.main import get_db_for_corpus, get_extraction_data

    # Validate unit exists
    data = get_extraction_data(corpus)
    unit = next((u for u in data.get("units", []) if u["id"] == unit_id), None)
    if unit is None:
        raise HTTPException(status_code=404, detail=f"Unit {unit_id} not found")

    if body.status not in ("approved", "rejected", "edited"):
        raise HTTPException(status_code=400, detail=f"Invalid status: {body.status}")

    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_UNIT_REVIEW, corpus=corpus, target=unit_id, verdict=body.status,
            rationale=body.note or "", detail={"edited_text": body.edited_text},
        ),
        policy=signing.policy_or_503(corpus),
    )
    cols = signing.signature_columns(verified, signing.operator_handle(request))

    db = await get_db_for_corpus(corpus, writable=True)
    try:
        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus, now_iso=now)
        change = await undo_svc.begin(db, corpus, "review_decisions", unit_id=unit_id)
        await db.execute(
            """
            INSERT INTO review_decisions (unit_id, corpus_name, status, edited_text, original_text, reviewer_note, reviewed_at, updated_at,
                                          decided_by, signer_did, decision_signature, signature_verified, signer_registered, operator)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(unit_id) DO UPDATE SET
                status = excluded.status,
                -- No text in the request means no new edit, not that the old one goes.
                edited_text = COALESCE(excluded.edited_text, edited_text),
                reviewer_note = excluded.reviewer_note,
                reviewed_at = excluded.reviewed_at,
                updated_at = excluded.updated_at,
                decided_by = excluded.decided_by,
                signer_did = excluded.signer_did,
                decision_signature = excluded.decision_signature,
                signature_verified = excluded.signature_verified,
                signer_registered = excluded.signer_registered,
                operator = excluded.operator
            """,
            (
                unit_id,
                corpus,
                body.status,
                body.edited_text,
                unit["text"],
                body.note or "",
                now,
                now,
                cols["decided_by"],
                cols["signer_did"],
                cols["decision_signature"],
                cols["signature_verified"],
                cols["signer_registered"],
                cols["operator"],
            ),
        )
        undo_id = await change.record()
        await db.commit()

        review = await _get_review_status(db, unit_id)
        return {**_merge_review(unit, review), "undo_id": undo_id}
    finally:
        await db.close()


@router.post("/units/bulk-approve")
async def bulk_approve(
    body: BulkApproveRequest,
    request: Request,
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """Batch-approve units by ID list or confidence threshold (optionally signed).

    A threshold approves only units nobody has decided on: the reviewer did not name them, so
    it must not overturn a rejection or an edit. Named units are approved whatever they were."""
    from api.main import get_db_for_corpus, get_extraction_data

    data = get_extraction_data(corpus)
    units = data.get("units", [])

    target_ids: list[str] = []
    if body.unit_ids:
        target_ids = body.unit_ids
        selector: dict[str, Any] = {"unit_ids": list(body.unit_ids)}
    elif body.confidence_min is not None:
        # The selection is computed once, here, and the signature (if any) must bind its
        # digest: what is approved below is exactly what the signer saw.
        target_ids = [u["id"] for u in units if u.get("confidence", 0) >= body.confidence_min]
        selector = {"confidence_min": body.confidence_min,
                    SELECTION_DIGEST_KEY: selection_digest(target_ids)}
    else:
        raise HTTPException(status_code=400, detail="Provide unit_ids or confidence_min")

    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_UNIT_BULK_APPROVE, corpus=corpus, target=CORPUS_WIDE_TARGET,
            verdict="approved", detail=selector,
        ),
        policy=signing.policy_or_503(corpus),
    )
    operator = signing.operator_handle(request)
    cols = signing.signature_columns(verified, operator)

    db = await get_db_for_corpus(corpus, writable=True)
    try:
        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus, now_iso=now)
        change = await undo_svc.begin(db, corpus, "review_decisions")
        units_by_id = {u["id"]: u for u in units}
        approved: list[str] = []
        for uid in target_ids:
            if uid not in units_by_id:
                continue
            cursor = await db.execute(
                """
                INSERT INTO review_decisions (unit_id, corpus_name, status, original_text, reviewer_note, reviewed_at, updated_at,
                                              decided_by, signer_did, decision_signature, signature_verified, signer_registered, operator)
                VALUES (?, ?, 'approved', ?, '', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(unit_id) DO UPDATE SET
                    status = 'approved',
                    reviewer_note = '',
                    reviewed_at = excluded.reviewed_at,
                    updated_at = excluded.updated_at,
                    decided_by = excluded.decided_by,
                    signer_did = excluded.signer_did,
                    decision_signature = excluded.decision_signature,
                    signature_verified = excluded.signature_verified,
                    signer_registered = excluded.signer_registered,
                    operator = excluded.operator
                WHERE ? OR review_decisions.status = 'unreviewed'
                """,
                (uid, corpus, units_by_id[uid]["text"], now, now, cols["decided_by"],
                 cols["signer_did"], cols["decision_signature"], cols["signature_verified"],
                 cols["signer_registered"], cols["operator"], bool(body.unit_ids)),
            )
            if cursor.rowcount:
                approved.append(uid)
        undo_id = await change.record()
        await db.commit()
        return {"approved_count": len(approved), "unit_ids": approved, "undo_id": undo_id,
                **signing.signer_view(verified, operator)}
    finally:
        await db.close()


@router.get("/review/stats")
async def review_stats(
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """Return review progress statistics."""
    from api.main import get_db_for_corpus, get_extraction_data

    data = get_extraction_data(corpus)
    units = data.get("units", [])
    total = len(units)

    db = await get_db_for_corpus(corpus)
    try:
        cursor = await db.execute(
            "SELECT unit_id, status FROM review_decisions WHERE corpus_name = ?", (corpus,))
        # A decision on a text the source no longer has is no progress on this corpus.
        present = {u["id"] for u in units}
        counts = Counter(row[1] for row in await cursor.fetchall() if row[0] in present)

        approved = counts.get("approved", 0)
        rejected = counts.get("rejected", 0)
        edited = counts.get("edited", 0)
        reviewed = approved + rejected + edited
        unreviewed = total - reviewed

        # Counts by confidence band
        high = len([u for u in units if u.get("confidence", 0) >= 0.8])
        medium = len([u for u in units if 0.5 <= u.get("confidence", 0) < 0.8])
        low = len([u for u in units if u.get("confidence", 0) < 0.5])

        return {
            "total": total,
            "approved": approved,
            "rejected": rejected,
            "edited": edited,
            "unreviewed": unreviewed,
            "by_confidence": {"high": high, "medium": medium, "low": low},
        }
    finally:
        await db.close()


# Every proposed-class route needs the operator's explicit opt-in and a local request
# (api/services/proposals.py, require_local_opt_in), in addition to the router's operator
# token check on writes (api/auth.py): decisions are attributed to the configured reviewer.
_LOCAL_ONLY = [Depends(proposal_svc.require_local_opt_in)]


@router.get("/proposed-classes", dependencies=_LOCAL_ONLY)
async def list_proposed_classes(
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """Every proposed class of the corpus with its current decision, from the ledger
    (read-only connection; no storage context or projection)."""
    ledger = proposal_svc.ledger_corpus(corpus)
    registry = await proposal_svc.load_registry_readonly(ledger)
    return proposal_svc.registry_view(ledger, registry)


@router.get("/proposed-classes/{label:path}", dependencies=_LOCAL_ONLY)
async def get_proposed_class(
    label: str,
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """One proposed class (resolved by label) with its current decision, from the ledger."""
    ledger = proposal_svc.ledger_corpus(corpus)
    registry = await proposal_svc.load_registry_readonly(ledger)
    proposal = None if registry is None else registry.by_label(label)
    if proposal is None:
        raise HTTPException(
            status_code=404, detail="no proposed class with this label in this corpus"
        )
    return {"corpus": ledger, **proposal_svc.proposal_view(proposal)}


@router.post("/proposed-classes/{label:path}/review", dependencies=_LOCAL_ONLY)
async def review_proposed_class(
    label: str,
    body: ProposedClassReviewRequest,
    request: Request,
    corpus: str = Query("default"),
) -> dict[str, Any]:
    """Record a review decision for a proposed new FOLIO class in the proposal ledger.

    The label resolves to the corpus's proposal ID through the registry. The decision is
    recorded by the configured human reviewer through ``ProposalStore.record_decisions``
    (whole-item validation, the PII gate, decision history), so it reaches the
    approved-only backlog. Every refusal writes nothing.

    A ``signature`` (signed decision) is verified by the store before anything is
    appended; a verified signer registered in the signers file is the decision's author
    (``decided_by`` is its handle), otherwise the configured reviewer is. The
    authenticated operator is recorded with the decision either way.
    """
    from folio_insights.proposals import ProposalStore
    from folio_insights.proposals.decisions import INPUT_STATUSES, DecisionInvalid
    from folio_insights.proposals.signed_decisions import DecisionSignatureRefused
    from folio_insights.proposals.store import DecisionNotRecorded, ReviewerRequired
    from folio_insights.storage.errors import (
        JournalStateChanged,
        OperationIdConflict,
        PiiRejected,
    )
    from folio_insights.storage.proposals import ProposalPayloadRefused

    reviewer_refusal: HTTPException | None = None
    try:
        decided_by: str | None = proposal_svc.configured_reviewer()
    except HTTPException as exc:
        # A signed decision by a registered signer is attributed to that signer and needs
        # no configured reviewer; anything else still gets this refusal (below).
        if body.signature is None:
            raise
        decided_by, reviewer_refusal = None, exc
    policy = signing.policy_or_503(corpus)
    if body.signature is None:
        try:
            policy.check_unsigned()
        except DecisionSignatureRefused as exc:
            raise signing.http_refusal(exc) from None
    operator = signing.operator_handle(request)
    ledger = proposal_svc.ledger_corpus(corpus)
    if body.status not in INPUT_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status: must be one of {sorted(INPUT_STATUSES)}; nothing was recorded",
        )
    explicit_op_id = None if body.op_id is None else proposal_svc.client_op_id(body.op_id)
    # Resolve the label read-only first: an unknown label (or corpus) never opens the
    # storage context or the projection.
    known = await proposal_svc.load_registry_readonly(ledger)
    if known is None or known.by_label(label) is None:
        raise HTTPException(
            status_code=404,
            detail="no proposed class with this label in this corpus; nothing was recorded",
        )

    async with proposal_svc.open_ledger(ledger) as ctx:
        if ctx is None:
            raise HTTPException(
                status_code=404,
                detail="no proposed class with this label in this corpus; nothing was recorded",
            )
        store = ProposalStore(ctx)
        registry = await store.load()
        proposal = registry.by_label(label)
        if proposal is None:
            raise HTTPException(
                status_code=404,
                detail="no proposed class with this label in this corpus; nothing was recorded",
            )
        pid = proposal.proposal_id
        item: dict[str, Any] = {"proposal_id": pid, "status": body.status,
                                "note": body.note or ""}
        if body.merge_into is not None:
            item["merge_into"] = body.merge_into
        if body.signature is not None:
            item["signature"] = body.signature
        op_id = explicit_op_id or proposal_svc.derived_op_id(
            ledger, decided_by or "signed", item, registry.head
        )
        try:
            result = await store.record_decisions(
                [item], op_id=op_id, decided_by=decided_by, operator=operator, policy=policy
            )
        except ReviewerRequired:
            raise reviewer_refusal or HTTPException(status_code=403, detail="no reviewer") from None
        except DecisionSignatureRefused as exc:
            raise signing.http_refusal(exc) from None
        except DecisionInvalid as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except (PiiRejected, ProposalPayloadRefused) as exc:
            raise HTTPException(
                status_code=422, detail=f"refused: {exc}; nothing was recorded"
            ) from None
        except OperationIdConflict:
            raise HTTPException(
                status_code=409,
                detail="op_id was already used for a different decision; nothing was recorded",
            ) from None
        except JournalStateChanged:
            raise HTTPException(
                status_code=409,
                detail="the proposal ledger changed during the request; retry. Nothing was recorded",
            ) from None
        except DecisionNotRecorded as exc:
            # Never answer 200 for a decision that decides nothing.
            logger.error("proposed-class decision not recorded: %s", exc)
            raise HTTPException(
                status_code=500,
                detail="the decision was appended but did not validate on read-back; it "
                "decides nothing. The server log names the reason",
            ) from None
        current = (await store.load()).get(pid)

    outcome = result["results"][pid]
    return {
        "label": label,
        "corpus": ledger,
        "proposal_id": pid,
        # The decision as of this operation (the original outcome on a replay).
        "status": outcome["status"],
        "decided_at": outcome["decided_at"],
        "reviewed_at": outcome["decided_at"],
        # The current decision, which a later operation may have changed since.
        "current_status": outcome["current_status"],
        "current_decided_at": outcome["current_decided_at"],
        "superseded": pid in result["superseded_since"],
        "decision": proposal_svc.decision_view(current.decision),
        "recorded": bool(result["recorded"]),
        "replayed": result["replayed"],
        "op_id": op_id,
        "ledger_position": result["position"],
        # Who authored this operation's decision (a verified signer DID, if any) and who
        # submitted it (the authenticated operator).
        "signer_did": current.decision.get("signer_did")
        if pid not in result["superseded_since"] else None,
        "signature_verified": current.decision.get("signature_verified", False) is True
        if pid not in result["superseded_since"] else False,
        "signer_registered": current.decision.get("signer_registered", False) is True
        if pid not in result["superseded_since"] else False,
        "operator": operator,
    }


@router.post("/review/reset")
async def reset_reviews(
    request: Request,
    corpus: str = Query("default"),
    body: ResetRequest | None = Body(None),
) -> dict[str, Any]:
    """Delete all unit review decisions for a corpus (destructive; optionally signed).

    Proposed-class decisions are not reset: they live in the append-only proposal
    ledger, and the legacy ``proposed_class_decisions`` table is read-only. A signed
    reset consumes its nonce in ``review.db`` (the record that it happened, and by whom)."""
    from api.main import get_db_for_corpus

    signature = None if body is None else body.signature
    verified = await signing.verify_or_refuse(
        signature,
        expected=ExpectedDecision(
            kind=KIND_UNIT_REVIEW_RESET, corpus=corpus, target=CORPUS_WIDE_TARGET,
            verdict="reset",
        ),
        policy=signing.policy_or_503(corpus),
    )
    operator = signing.operator_handle(request)

    db = await get_db_for_corpus(corpus, writable=True)
    try:
        await signing.prepare_write(db, verified, corpus=corpus, now_iso=_now_iso())
        cursor = await db.execute(
            "DELETE FROM review_decisions WHERE corpus_name = ?",
            (corpus,),
        )
        deleted = cursor.rowcount
        await db.commit()
        return {"deleted": deleted, "corpus": corpus, **signing.signer_view(verified, operator)}
    finally:
        await db.close()
