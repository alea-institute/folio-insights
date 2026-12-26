"""Discovery trigger, SSE stream, task CRUD, review, contradiction,
hierarchy edit, source authority, and statistics endpoints.

POST /api/v1/corpus/{corpus_id}/discover         -- Enqueue a discovery job (durable queue)
GET  /api/v1/corpus/{corpus_id}/discover/stream   -- SSE progress stream (queue state)
GET  /api/v1/corpus/{corpus_id}/discover/job      -- Current discovery job
POST /api/v1/corpus/{corpus_id}/discover/job/cancel       -- Cancel at a stage boundary
POST /api/v1/corpus/{corpus_id}/discover/job/credentials  -- Re-supply the API key
POST /api/v1/corpus/{corpus_id}/discover/job/resume       -- Resume after the spend cap
GET  /api/v1/corpus/{corpus_id}/discovery/diff    -- Latest discovery diff
GET  /api/v1/corpus/{corpus_id}/tasks/tree        -- Task hierarchy tree
GET  /api/v1/corpus/{corpus_id}/tasks/{task_id}   -- Single task detail
GET  /api/v1/corpus/{corpus_id}/tasks/{task_id}/units -- Units for a task
POST /api/v1/corpus/{corpus_id}/tasks/{task_id}/review -- Review a task
POST /api/v1/corpus/{corpus_id}/tasks/bulk-approve     -- Bulk approve tasks
POST /api/v1/corpus/{corpus_id}/tasks                  -- Create manual task
DELETE /api/v1/corpus/{corpus_id}/tasks/{task_id}       -- Delete a task
POST /api/v1/corpus/{corpus_id}/tasks/hierarchy-edit    -- Record hierarchy edit
GET  /api/v1/corpus/{corpus_id}/contradictions          -- List contradictions
GET  /api/v1/corpus/{corpus_id}/contradictions/{id}     -- Single contradiction
POST /api/v1/corpus/{corpus_id}/contradictions/{id}/resolve -- Resolve
GET  /api/v1/corpus/{corpus_id}/source-authority        -- List source authority
PUT  /api/v1/corpus/{corpus_id}/source-authority        -- Upsert source authority
GET  /api/v1/corpus/{corpus_id}/discovery/stats         -- Discovery statistics

Signed decisions (drain plan U9, R16). Every route that changes task or contradiction
decision state accepts an optional signed decision (``signature``) and, with
``FOLIO_INSIGHTS_REQUIRE_SIGNED_DECISIONS=1``, refuses a request without one: task review
(``task_review``), bulk approve (``task_bulk_approve``), create (``task_create``),
delete (``task_delete``), hierarchy edit (``hierarchy_edit``) and contradiction
resolution (``contradiction_resolve``). Each route's docstring names the body it must
sign; ``api/services/decision_signatures.py`` lists the state-changing routes that are
out of scope and why. The affected row (the task, the ``hierarchy_edits`` record of a
delete or edit, the contradiction) records the signer, ``signature_verified``,
``signer_registered`` and the operator, and the signer's nonce is consumed in the same
transaction.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request, Response
from sse_starlette.sse import EventSourceResponse

from api.auth import WRITE_GUARD
from api.services import decision_signatures as signing
from api.services import undo as undo_svc
from folio_insights.persistence.review_db import (
    keep_removed_labels,
    present_signature_columns,
)
from folio_insights.proposals.signed_decisions import (
    CORPUS_WIDE_TARGET,
    KIND_CONTRADICTION_RESOLVE,
    KIND_HIERARCHY_EDIT,
    KIND_TASK_BULK_APPROVE,
    KIND_TASK_CREATE,
    KIND_TASK_DELETE,
    KIND_TASK_REVIEW,
    SELECTION_DIGEST_KEY,
    ExpectedDecision,
    selection_digest,
)
from api.models.discovery import (
    ContradictionResolveRequest,
    ContradictionResponse,
    DiscoveryDiffEntry,
    DiscoveryStats,
    HierarchyEditRequest,
    SourceAuthorityRequest,
    TaskBulkApproveRequest,
    TaskCreateRequest,
    TaskDeleteRequest,
    TaskResponse,
    TaskReviewRequest,
)
from api.models.processing import STREAM_END_STATUSES
from api.routes.processing import (
    CONTROL_TOKEN_HEADER,
    LLMJobOptions,
    ResumeRequest,
    cancel_latest,
    llm_payload,
    resume_latest,
    resupply_latest,
    submit_or_http_error,
)
from api.services.job_manager import DISCOVER_KIND, QueueJobView, get_queue, reset_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["discovery"], dependencies=WRITE_GUARD)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _output_dir() -> Path:
    """Lazy import to avoid circular dependency with api.main."""
    from api.main import _output_dir

    return _output_dir


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_discovery_job_manager: QueueJobView | None = None


def get_discovery_job_manager() -> QueueJobView:
    """The discovery-job view over the durable queue (keys: ``<corpus>_discovery``)."""
    global _discovery_job_manager
    if _discovery_job_manager is None:
        _discovery_job_manager = QueueJobView(
            get_queue(), DISCOVER_KIND, corpus_suffix="_discovery"
        )
    return _discovery_job_manager


def reset_discovery_job_manager() -> None:
    """Reset the singleton and the process job runtime (used by tests)."""
    global _discovery_job_manager
    _discovery_job_manager = None
    reset_runtime()


async def _get_db(corpus_id: str, *, writable: bool = False):
    """An aiosqlite connection to the corpus's review.db: read-only (creating nothing) unless
    *writable*, which a state-changing route passes (``api.main.get_db_for_corpus``)."""
    from api.main import get_db_for_corpus

    return await get_db_for_corpus(corpus_id, writable=writable)


def _corpus_dir(corpus_id: str) -> Path:
    return _output_dir() / corpus_id


# ---------------------------------------------------------------------------
# Discovery trigger and streaming
# ---------------------------------------------------------------------------


@router.post("/corpus/{corpus_id}/discover", status_code=202)
async def start_discovery(
    corpus_id: str,
    options: LLMJobOptions | None = None,
    x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    """Enqueue the task discovery pipeline for a corpus.

    Returns 202 Accepted with the job id. A worker runs it from the durable queue; follow it on
    the SSE stream endpoint. The LLM key (bring your own) goes in ``X-LLM-API-Key``.
    """
    output = _output_dir()
    corpus_meta = output / corpus_id / "corpus-meta.json"
    if not corpus_meta.exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")

    # Require extraction output
    extraction = output / corpus_id / "extraction.json"
    if not extraction.exists():
        raise HTTPException(
            status_code=404,
            detail="Extraction output not found. Run extraction pipeline first.",
        )

    payload = {
        "corpus_name": corpus_id,
        "output_dir": str(output.resolve()),
        "llm": llm_payload(options),
    }
    try:
        return await asyncio.to_thread(
            submit_or_http_error, get_discovery_job_manager(), corpus_id=corpus_id,
            payload=payload, api_key=x_llm_api_key, idempotency_key=idempotency_key,
        )
    except HTTPException as exc:
        if exc.status_code == 409 and str(exc.detail).startswith("Processing already"):
            raise HTTPException(status_code=409, detail="Discovery already in progress") from None
        raise


@router.get("/corpus/{corpus_id}/discover/stream")
async def stream_discovery_progress(corpus_id: str):
    """SSE event stream for real-time discovery progress."""
    return EventSourceResponse(_discovery_event_generator(corpus_id))


async def _discovery_event_generator(corpus_id: str):
    """Yield SSE events by polling the discovery job's queue state."""
    jm = get_discovery_job_manager()
    discovery_key = f"{corpus_id}_discovery"
    last_status = None
    last_activity_count = 0

    while True:
        job = await jm.load_by_corpus(discovery_key)

        if job is None:
            yield {
                "event": "error",
                "data": json.dumps({"error": "No discovery job found"}),
            }
            return

        # Emit status change
        if job.status != last_status:
            last_status = job.status
            yield {
                "event": "status",
                "data": json.dumps({
                    "job_id": str(job.id),
                    "status": job.status.value,
                    "stage": job.current_stage,
                    "progress": job.progress_pct,
                }),
            }

        # Emit new activity log entries
        if len(job.activity_log) > last_activity_count:
            for entry in job.activity_log[last_activity_count:]:
                yield {
                    "event": "activity",
                    "data": json.dumps({
                        "timestamp": entry.timestamp,
                        "stage": entry.stage,
                        "message": entry.message,
                    }),
                }
            last_activity_count = len(job.activity_log)

        # Terminal or paused state: emit complete and exit
        if job.status in STREAM_END_STATUSES:
            yield {
                "event": "complete",
                "data": json.dumps({
                    "status": job.status.value,
                    "total_tasks": job.total_units,
                    "error": job.error,
                }),
            }
            return

        await asyncio.sleep(0.5)


@router.get("/corpus/{corpus_id}/discover/job")
async def get_discovery_job(corpus_id: str) -> dict:
    """Return the current discovery job for a corpus, or 404."""
    jm = get_discovery_job_manager()
    job = await jm.load_by_corpus(f"{corpus_id}_discovery")
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"No discovery job found for corpus '{corpus_id}'",
        )
    return job.model_dump()


@router.post("/corpus/{corpus_id}/discover/job/cancel")
async def cancel_discovery_job(
    corpus_id: str,
    x_job_control_token: str | None = Header(default=None, alias=CONTROL_TOKEN_HEADER),
) -> dict:
    """Cancel the corpus's discovery job: now if waiting, else at the next stage boundary."""
    return await asyncio.to_thread(cancel_latest, get_discovery_job_manager(), corpus_id,
                                   x_job_control_token)


@router.post("/corpus/{corpus_id}/discover/job/credentials")
async def resupply_discovery_credentials(
    corpus_id: str,
    x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
    x_job_control_token: str | None = Header(default=None, alias=CONTROL_TOKEN_HEADER),
) -> dict:
    """Re-supply the LLM API key to a discovery job paused as ``needs_credentials``."""
    return await asyncio.to_thread(
        resupply_latest, get_discovery_job_manager(), corpus_id, x_llm_api_key,
        x_job_control_token,
    )


@router.post("/corpus/{corpus_id}/discover/job/resume")
async def resume_discovery_job(
    corpus_id: str,
    body: ResumeRequest | None = None,
    x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
    x_job_control_token: str | None = Header(default=None, alias=CONTROL_TOKEN_HEADER),
) -> dict:
    """Resume a ``budget_exhausted`` discovery job, optionally with a higher cap."""
    return await asyncio.to_thread(resume_latest, get_discovery_job_manager(), corpus_id, body,
                                   x_job_control_token, x_llm_api_key)


@router.get("/corpus/{corpus_id}/discovery/diff")
async def get_discovery_diff(corpus_id: str) -> list[DiscoveryDiffEntry]:
    """Return the latest discovery diff as a list of DiscoveryDiffEntry objects.

    Reads discovery_diff.json written by TaskDiscoveryOrchestrator._compute_diff().
    Returns [] if no diff file exists (first run).
    """
    diff_path = _corpus_dir(corpus_id) / "discovery_diff.json"
    if not diff_path.exists():
        return []
    data = json.loads(diff_path.read_text(encoding="utf-8"))
    return [DiscoveryDiffEntry(**entry) for entry in data]


# ---------------------------------------------------------------------------
# Task tree
# ---------------------------------------------------------------------------


def _units_naming_a_jurisdiction(units: list[dict]) -> set[str]:
    """The units whose text says that their rule depends on the jurisdiction."""
    from folio_insights.pipeline.discovery.stages.hierarchy_construction import (
        mentions_jurisdiction,
    )

    return {u["id"] for u in units if mentions_jurisdiction(u.get("text", ""))}


@router.get("/corpus/{corpus_id}/tasks/tree")
async def get_task_tree(
    corpus_id: str,
    mode: str = Query("tasks_only", description="tasks_only or all_concepts"),
) -> list[dict]:
    """Return task hierarchy as nested tree.

    Loads from task_decisions table joined with task_unit_links for counts.
    """
    db = await _get_db(corpus_id)
    try:
        # Load tasks
        cursor = await db.execute(
            "SELECT * FROM task_decisions WHERE corpus_name = ? "
            "ORDER BY canonical_order, label",
            (corpus_id,),
        )
        rows = await cursor.fetchall()

        if not rows:
            return []

        # Load unit counts per task, and how many units no heading or cluster claimed
        unit_cursor = await db.execute(
            "SELECT task_id, COUNT(*) as cnt, SUM(assignment_source = 'orphan') as strays "
            "FROM task_unit_links "
            "WHERE corpus_name = ? GROUP BY task_id",
            (corpus_id,),
        )
        unit_counts_rows = await unit_cursor.fetchall()
        unit_counts = {r["task_id"]: r["cnt"] for r in unit_counts_rows}
        with_orphans = {r["task_id"] for r in unit_counts_rows if r["strays"]}

        from api.main import get_extraction_data

        named = _units_naming_a_jurisdiction(get_extraction_data(corpus_id).get("units", []))
        link_cursor = await db.execute(
            "SELECT task_id, unit_id FROM task_unit_links WHERE corpus_name = ?", (corpus_id,))
        jurisdictional = {r["task_id"] for r in await link_cursor.fetchall()
                          if r["unit_id"] in named}

        # Check contradictions per task
        contra_cursor = await db.execute(
            "SELECT task_id, COUNT(*) as cnt FROM contradictions "
            "WHERE corpus_name = ? AND resolution IS NULL GROUP BY task_id",
            (corpus_id,),
        )
        contra_rows = await contra_cursor.fetchall()
        contra_counts = {r["task_id"]: r["cnt"] for r in contra_rows}

        # Build flat nodes
        nodes = {}
        present = await present_signature_columns(db, "task_decisions")
        for row in rows:
            tid = row["task_id"]
            nodes[tid] = {
                "id": tid,
                "label": row["edited_label"] or row["label"],
                "folio_iri": row["folio_iri"],
                "parent_id": row["parent_task_id"],
                "unit_count": unit_counts.get(tid, 0),
                "review_status": row["status"],
                "has_contradictions": contra_counts.get(tid, 0) > 0,
                "has_orphans": tid in with_orphans,
                "is_jurisdiction_sensitive": tid in jurisdictional,
                "is_procedural": bool(row["is_procedural"]),
                "canonical_order": row["canonical_order"],
                "is_manual": bool(row["is_manual"]),
                "is_task": True,
                "depth": 0,
                "children": [],
                **signing.authorship_view(row, present),
            }

        # Compute depth
        def _compute_depth(node_id: str, visited: set | None = None) -> int:
            if visited is None:
                visited = set()
            if node_id in visited:
                return 0
            visited.add(node_id)
            node = nodes.get(node_id)
            if not node or not node["parent_id"]:
                return 0
            return 1 + _compute_depth(node["parent_id"], visited)

        for tid in nodes:
            nodes[tid]["depth"] = _compute_depth(tid)

        # Build tree structure
        roots = []
        for tid, node in nodes.items():
            parent_id = node["parent_id"]
            if parent_id and parent_id in nodes:
                nodes[parent_id]["children"].append(node)
            else:
                roots.append(node)

        return roots

    finally:
        await db.close()


@router.get("/corpus/{corpus_id}/tasks/{task_id}")
async def get_task(corpus_id: str, task_id: str) -> TaskResponse:
    """Return single task with full detail."""
    db = await _get_db(corpus_id)
    try:
        cursor = await db.execute(
            "SELECT * FROM task_decisions WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")

        # Get unit type counts
        unit_cursor = await db.execute(
            "SELECT tul.unit_id, tul.assignment_source FROM task_unit_links tul "
            "WHERE tul.task_id = ? AND tul.corpus_name = ?",
            (task_id, corpus_id),
        )
        unit_rows = await unit_cursor.fetchall()
        unit_ids = [r["unit_id"] for r in unit_rows]

        # Load extraction data for unit types
        from api.main import get_extraction_data

        data = get_extraction_data(corpus_id)
        units = data.get("units", [])
        unit_map = {u["id"]: u for u in units}

        type_counts: dict[str, int] = defaultdict(int)
        for uid in unit_ids:
            u = unit_map.get(uid)
            if u:
                type_counts[u.get("unit_type", "unknown")] += 1

        # Check contradictions
        contra_cursor = await db.execute(
            "SELECT COUNT(*) FROM contradictions "
            "WHERE task_id = ? AND corpus_name = ? AND resolution IS NULL",
            (task_id, corpus_id),
        )
        contra_row = await contra_cursor.fetchone()
        has_contradictions = (contra_row[0] or 0) > 0
        authorship = signing.authorship_view(
            row, await present_signature_columns(db, "task_decisions")
        )

        return TaskResponse(
            id=row["task_id"],
            label=row["edited_label"] or row["label"],
            folio_iri=row["folio_iri"],
            parent_task_id=row["parent_task_id"],
            is_procedural=bool(row["is_procedural"]),
            canonical_order=row["canonical_order"],
            is_manual=bool(row["is_manual"]),
            review_status=row["status"],
            unit_type_counts=dict(type_counts),
            has_contradictions=has_contradictions,
            has_orphans=any(r["assignment_source"] == "orphan" for r in unit_rows),
            is_jurisdiction_sensitive=bool(_units_naming_a_jurisdiction(
                [unit_map[uid] for uid in unit_ids if uid in unit_map])),
            **authorship,
        )

    finally:
        await db.close()


@router.get("/corpus/{corpus_id}/tasks/{task_id}/units")
async def get_task_units(corpus_id: str, task_id: str) -> list[dict]:
    """Return knowledge units linked to this task, each with its review decision."""
    db = await _get_db(corpus_id)
    try:
        cursor = await db.execute(
            "SELECT unit_id, is_canonical, confidence, assignment_source FROM task_unit_links "
            "WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )
        rows = await cursor.fetchall()
        unit_ids = {r["unit_id"]: r for r in rows}

        if not unit_ids:
            return []

        from api.main import get_extraction_data
        from api.routes.review import _get_review_status, _merge_review
        from folio_insights.pipeline.discovery.stages.hierarchy_construction import (
            mentions_jurisdiction,
        )

        data = get_extraction_data(corpus_id)
        units = data.get("units", [])
        signed_columns = await present_signature_columns(db, "review_decisions")

        result = []
        for u in units:
            if u["id"] in unit_ids:
                link = unit_ids[u["id"]]
                review = await _get_review_status(db, u["id"], signed_columns=signed_columns)
                result.append({
                    **_merge_review(u, review),
                    "is_canonical": bool(link["is_canonical"]),
                    "assignment_confidence": link["confidence"],
                    "is_orphan": link["assignment_source"] == "orphan",
                    "is_jurisdiction_sensitive": mentions_jurisdiction(u.get("text", "")),
                })

        from api.routes.review import attach_earlier_decisions

        return await attach_earlier_decisions(db, corpus_id, units, result)

    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Task review
# ---------------------------------------------------------------------------


@router.post("/corpus/{corpus_id}/tasks/{task_id}/review")
async def review_task(
    corpus_id: str,
    task_id: str,
    body: TaskReviewRequest,
    request: Request,
) -> TaskResponse:
    """Submit a review decision for a task.

    An optional ``signature`` (signed decision, drain plan U9) is verified before
    anything is stored: kind ``task_review``, target the task ID, verdict the status,
    rationale the note, detail ``{"edited_label": ...}``. The row records the signer DID,
    ``signature_verified`` and the authenticated operator
    (``api/services/decision_signatures.py``)."""
    if body.status not in ("approved", "rejected", "edited"):
        raise HTTPException(status_code=400, detail=f"Invalid status: {body.status}")

    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_TASK_REVIEW, corpus=corpus_id, target=task_id, verdict=body.status,
            rationale=body.note or "", detail={"edited_label": body.edited_label},
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    cols = signing.signature_columns(verified, signing.operator_handle(request))

    db = await _get_db(corpus_id, writable=True)
    try:
        # Verify task exists
        cursor = await db.execute(
            "SELECT * FROM task_decisions WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")

        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        change = await undo_svc.begin(db, corpus_id, "task_decisions")
        await db.execute(
            """
            UPDATE task_decisions SET
                status = ?,
                -- No label in the request means no new edit, not that the old one goes.
                edited_label = COALESCE(?, edited_label),
                reviewer_note = ?,
                reviewed_at = ?,
                updated_at = ?,
            """ + signing.set_clause() + """
            WHERE task_id = ? AND corpus_name = ?
            """,
            (
                body.status,
                body.edited_label,
                body.note or "",
                now,
                now,
                *signing.write_args(cols),
                task_id,
                corpus_id,
            ),
        )
        undo_id = await change.record()
        await db.commit()

    finally:
        await db.close()

    # Return updated task
    return (await get_task(corpus_id, task_id)).model_copy(update={"undo_id": undo_id})


@router.post("/corpus/{corpus_id}/tasks/bulk-approve")
async def bulk_approve_tasks(
    corpus_id: str,
    body: TaskBulkApproveRequest,
    request: Request,
) -> dict:
    """Approve all tasks matching criteria (specific IDs or confidence >= threshold).

    An optional ``signature`` (signed decision, drain plan U9) is verified first: kind
    ``task_bulk_approve``, target ``"*"``, verdict ``approved``, detail
    ``{"task_ids": [...]}`` or, for a threshold, ``{"confidence_min": x,
    "selection_sha256": d}``. ``d`` is ``signed_decisions.selection_digest`` of the IDs
    the threshold selects in ``task_tree.json``; the server computes the selection once,
    at request time and binds the signature to its digest (a different selection answers
    409).

    A threshold approves only the selected tasks nobody has decided on: the reviewer did not
    name them, so it must not overturn a rejection or an edit. Named tasks are approved
    whatever they were. ``task_ids`` in the answer lists what was approved."""
    if body.task_ids:
        target_ids = list(body.task_ids)
        selector: dict = {"task_ids": list(body.task_ids)}
    elif body.confidence_min is not None:
        target_ids = []
        tree_path = _corpus_dir(corpus_id) / "task_tree.json"
        if tree_path.exists():
            tree_data = json.loads(tree_path.read_text(encoding="utf-8"))
            target_ids = [
                t["id"] for t in tree_data
                if t.get("confidence", 0) >= body.confidence_min
            ]
        selector = {"confidence_min": body.confidence_min,
                    SELECTION_DIGEST_KEY: selection_digest(target_ids)}
    else:
        raise HTTPException(status_code=400, detail="Provide task_ids or confidence_min")
    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_TASK_BULK_APPROVE, corpus=corpus_id, target=CORPUS_WIDE_TARGET,
            verdict="approved", detail=selector,
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    operator = signing.operator_handle(request)
    cols = signing.signature_columns(verified, operator)

    db = await _get_db(corpus_id, writable=True)
    try:
        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        change = await undo_svc.begin(db, corpus_id, "task_decisions")
        approved: list[str] = []
        for tid in target_ids:
            cursor = await db.execute(
                "UPDATE task_decisions SET status = 'approved', "
                "reviewed_at = ?, updated_at = ?, " + signing.set_clause()
                + " WHERE task_id = ? AND corpus_name = ? AND (? OR status = 'unreviewed')",
                (now, now, *signing.write_args(cols), tid, corpus_id, bool(body.task_ids)),
            )
            if cursor.rowcount:
                approved.append(tid)
        undo_id = await change.record()
        await db.commit()
        return {"approved_count": len(approved), "task_ids": approved, "undo_id": undo_id,
                **signing.signer_view(verified, operator)}

    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Task CRUD
# ---------------------------------------------------------------------------


@router.post("/corpus/{corpus_id}/tasks", status_code=201)
async def create_task(
    corpus_id: str, body: TaskCreateRequest, request: Request
) -> TaskResponse:
    """Create a manually-created task (is_manual=1).

    An optional ``signature`` (signed decision, drain plan U9) is verified first: kind
    ``task_create``, target ``"*"`` (the task gets its ID here), verdict ``create``,
    detail ``{"label", "folio_iri", "parent_task_id", "is_procedural"}`` exactly as sent.
    The new row records the signer."""
    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_TASK_CREATE, corpus=corpus_id, target=CORPUS_WIDE_TARGET,
            verdict="create",
            detail={"label": body.label, "folio_iri": body.folio_iri,
                    "parent_task_id": body.parent_task_id,
                    "is_procedural": body.is_procedural},
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    cols = signing.signature_columns(verified, signing.operator_handle(request))

    db = await _get_db(corpus_id, writable=True)
    try:
        task_id = str(uuid4())
        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        change = await undo_svc.begin(db, corpus_id)
        await db.execute(
            """
            INSERT INTO task_decisions
                (task_id, corpus_name, folio_iri, label, parent_task_id,
                 is_procedural, is_manual, status, created_at, updated_at, """
            + ", ".join(signing.WRITE_COLUMNS) + """)
            VALUES (?, ?, ?, ?, ?, ?, 1, 'unreviewed', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                corpus_id,
                body.folio_iri,
                body.label,
                body.parent_task_id,
                int(body.is_procedural),
                now,
                now,
                *signing.write_args(cols),
            ),
        )
        undo_id = await change.record()
        await db.commit()

    finally:
        await db.close()

    return (await get_task(corpus_id, task_id)).model_copy(update={"undo_id": undo_id})


@router.delete("/corpus/{corpus_id}/tasks/{task_id}", status_code=204)
async def delete_task(
    corpus_id: str,
    task_id: str,
    request: Request,
    body: TaskDeleteRequest | None = Body(None),
) -> Response:
    """Delete a task and reassign linked units to orphan status.

    An optional JSON body ``{"signature": ...}`` (signed decision, drain plan U9) is
    verified first: kind ``task_delete``, target the task ID, verdict ``delete``. The
    task row is deleted, so the ``hierarchy_edits`` record of the delete records the
    signer."""
    verified = await signing.verify_or_refuse(
        None if body is None else body.signature,
        expected=ExpectedDecision(
            kind=KIND_TASK_DELETE, corpus=corpus_id, target=task_id, verdict="delete",
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    cols = signing.signature_columns(verified, signing.operator_handle(request))

    db = await _get_db(corpus_id, writable=True)
    try:
        # Verify task exists
        cursor = await db.execute(
            "SELECT task_id, label, parent_task_id FROM task_decisions "
            "WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")

        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        await _reparent(db, corpus_id, task_id, row["parent_task_id"], now)

        # Remove unit links (orphan the units), and remember them: the next discovery run
        # must not move them to another task.
        await db.execute(
            "INSERT OR IGNORE INTO deleted_task_units (corpus_name, task_id, unit_id) "
            "SELECT corpus_name, task_id, unit_id FROM task_unit_links "
            "WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )
        await db.execute(
            "DELETE FROM task_unit_links WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )

        # Record hierarchy edit (with its author: the task row is about to go)
        await db.execute(
            "INSERT INTO hierarchy_edits (corpus_name, edit_type, source_task_id, detail, "
            + ", ".join(signing.WRITE_COLUMNS) + ") "
            "VALUES (?, 'delete', ?, ?, ?, ?, ?, ?, ?, ?)",
            (corpus_id, task_id, f"Deleted task: {row['label']}", *signing.write_args(cols)),
        )

        # Delete the task
        await keep_removed_labels(db, corpus_id, task_id)
        await db.execute(
            "DELETE FROM task_decisions WHERE task_id = ? AND corpus_name = ?",
            (task_id, corpus_id),
        )

        await db.commit()

    finally:
        await db.close()

    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Hierarchy edits
# ---------------------------------------------------------------------------


async def _parents(db: Any, corpus_id: str) -> dict[str, str | None]:
    """Every task of the corpus and its parent."""
    cursor = await db.execute(
        "SELECT task_id, parent_task_id FROM task_decisions WHERE corpus_name = ?", (corpus_id,)
    )
    return {r["task_id"]: r["parent_task_id"] for r in await cursor.fetchall()}


def _is_under(task_id: str | None, ancestor: str, parents: dict[str, str | None]) -> bool:
    """True if ``task_id`` is ``ancestor`` or sits anywhere below it."""
    seen: set[str] = set()
    while task_id and task_id not in seen:
        if task_id == ancestor:
            return True
        seen.add(task_id)
        task_id = parents.get(task_id)
    return False


async def _reparent(
    db: Any, corpus_id: str, old: str, new: str | None, now: str
) -> None:
    """Give the children of ``old`` a new parent, before ``old`` goes away."""
    await db.execute(
        "UPDATE task_decisions SET parent_task_id = ?, updated_at = ? "
        "WHERE parent_task_id = ? AND corpus_name = ?",
        (new, now, old, corpus_id),
    )


async def _move_contradictions(db: Any, corpus_id: str, source: str, target: str) -> None:
    """Give ``target`` the contradictions of ``source``, before ``source`` goes away.

    Both may hold the same pair of units, and a task holds a pair once. A resolved row then wins
    over an open one, and otherwise the target's own row stays.
    """
    await db.execute(
        "DELETE FROM contradictions WHERE task_id = ? AND corpus_name = ? AND resolution IS NULL "
        "AND EXISTS (SELECT 1 FROM contradictions s WHERE s.task_id = ? "
        "AND s.corpus_name = contradictions.corpus_name AND s.resolution IS NOT NULL "
        "AND s.unit_id_a = contradictions.unit_id_a AND s.unit_id_b = contradictions.unit_id_b)",
        (target, corpus_id, source),
    )
    await db.execute(
        "UPDATE OR IGNORE contradictions SET task_id = ? WHERE task_id = ? AND corpus_name = ?",
        (target, source, corpus_id),
    )
    await db.execute(
        "DELETE FROM contradictions WHERE task_id = ? AND corpus_name = ?", (source, corpus_id)
    )


@router.post("/corpus/{corpus_id}/tasks/hierarchy-edit")
async def hierarchy_edit(
    corpus_id: str, body: HierarchyEditRequest, request: Request
) -> dict:
    """Record a hierarchy edit and apply structural changes.

    An optional ``signature`` (signed decision, drain plan U9) is verified first: kind
    ``hierarchy_edit``, target the source task ID (``"*"`` when none), verdict the edit
    type, rationale the ``detail`` text, detail ``{"target_task_id": ...}``. The
    ``hierarchy_edits`` record of the edit records the signer."""
    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_HIERARCHY_EDIT, corpus=corpus_id,
            target=body.source_task_id or CORPUS_WIDE_TARGET, verdict=body.edit_type,
            rationale=body.detail or "", detail={"target_task_id": body.target_task_id},
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    operator = signing.operator_handle(request)
    cols = signing.signature_columns(verified, operator)

    db = await _get_db(corpus_id, writable=True)
    try:
        now = _now_iso()
        parents: dict[str, str | None] = {}
        source, target = body.source_task_id, body.target_task_id
        if body.edit_type in ("move", "merge") and source and target:
            parents = await _parents(db, corpus_id)
            for task_id in (source, target):
                if task_id not in parents:
                    raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
            if source == target:
                raise HTTPException(
                    status_code=409, detail=f"A task cannot {body.edit_type} into itself"
                )
            if body.edit_type == "move" and _is_under(target, source, parents):
                raise HTTPException(
                    status_code=409, detail="A task cannot move under one of its own subtasks"
                )
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        change = await undo_svc.begin(db, corpus_id)

        # Record the edit
        await db.execute(
            "INSERT INTO hierarchy_edits "
            "(corpus_name, edit_type, source_task_id, target_task_id, detail, "
            + ", ".join(signing.WRITE_COLUMNS) + ") "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                corpus_id,
                body.edit_type,
                body.source_task_id,
                body.target_task_id,
                body.detail,
                *signing.write_args(cols),
            ),
        )

        if body.edit_type == "move" and body.source_task_id and body.target_task_id:
            # Move: update parent_task_id
            await db.execute(
                "UPDATE task_decisions SET parent_task_id = ?, updated_at = ? "
                "WHERE task_id = ? AND corpus_name = ?",
                (body.target_task_id, now, body.source_task_id, corpus_id),
            )

        elif body.edit_type == "merge" and body.source_task_id and body.target_task_id:
            # Merge: move all unit links from source to target, then delete source
            await db.execute(
                """
                UPDATE OR IGNORE task_unit_links SET task_id = ?
                WHERE task_id = ? AND corpus_name = ?
                """,
                (body.target_task_id, body.source_task_id, corpus_id),
            )
            # Delete remaining links that conflicted (duplicates)
            await db.execute(
                "DELETE FROM task_unit_links WHERE task_id = ? AND corpus_name = ?",
                (body.source_task_id, corpus_id),
            )
            # The merged task's subtasks and contradictions go to the target too. If the target
            # is one of those subtasks, it takes the merged task's place first.
            if _is_under(body.target_task_id, body.source_task_id, parents):
                await db.execute(
                    "UPDATE task_decisions SET parent_task_id = ?, updated_at = ? "
                    "WHERE task_id = ? AND corpus_name = ?",
                    (parents[body.source_task_id], now, body.target_task_id, corpus_id),
                )
            await _reparent(db, corpus_id, body.source_task_id, body.target_task_id, now)
            await _move_contradictions(db, corpus_id, body.source_task_id, body.target_task_id)
            # Delete the merged task
            await keep_removed_labels(db, corpus_id, body.source_task_id)
            await db.execute(
                "DELETE FROM task_decisions WHERE task_id = ? AND corpus_name = ?",
                (body.source_task_id, corpus_id),
            )

        undo_id = await change.record()
        await db.commit()
        return {"status": "ok", "edit_type": body.edit_type, "undo_id": undo_id,
                **signing.signer_view(verified, operator)}

    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


@router.post("/corpus/{corpus_id}/undo/{undo_id}")
async def undo_decision(corpus_id: str, undo_id: int, request: Request) -> dict:
    """Undo one decision, by the ``undo_id`` its route returned.

    Unit and task reviews, bulk approvals, new tasks, moves, merges, and resolved
    contradictions can be undone, the newest 50 of a corpus. 409, with nothing undone, when a row
    of the decision changed since. A server that requires signed decisions refuses this with 403:
    an undo carries no signature."""
    await signing.verify_or_refuse(
        None,
        expected=ExpectedDecision(
            kind="undo", corpus=corpus_id, target=str(undo_id), verdict="undo"),
        policy=signing.policy_or_503(corpus_id),
    )
    db = await _get_db(corpus_id, writable=True)
    try:
        await undo_svc.undo(db, corpus_id, undo_id, now=_now_iso(),
                            operator=signing.operator_handle(request))
    except undo_svc.UndoUnknown:
        raise HTTPException(status_code=404, detail="Nothing to undo") from None
    except undo_svc.UndoConflict:
        raise HTTPException(
            status_code=409, detail="Something changed since, so nothing was undone") from None
    finally:
        await db.close()
    return {"undone": undo_id}


# ---------------------------------------------------------------------------
# Contradictions
# ---------------------------------------------------------------------------


def _contradiction_response(r, present: tuple[str, ...]) -> ContradictionResponse:
    """A ``contradictions`` row as the API answer, with the resolution's authorship."""
    return ContradictionResponse(
        id=r["id"],
        task_id=r["task_id"],
        unit_id_a=r["unit_id_a"],
        unit_id_b=r["unit_id_b"],
        nli_score=r["nli_score"],
        contradiction_type=r["contradiction_type"],
        resolution=r["resolution"],
        resolved_text=r["resolved_text"],
        resolver_note=r["resolver_note"],
        **signing.authorship_view(r, present),
    )


@router.get("/corpus/{corpus_id}/contradictions")
async def list_contradictions(
    corpus_id: str,
    status: str | None = Query(None, description="Filter: 'unresolved' or 'resolved'"),
) -> list[ContradictionResponse]:
    """List all contradictions for the corpus."""
    db = await _get_db(corpus_id)
    try:
        if status == "unresolved":
            cursor = await db.execute(
                "SELECT * FROM contradictions "
                "WHERE corpus_name = ? AND resolution IS NULL "
                "ORDER BY id",
                (corpus_id,),
            )
        elif status == "resolved":
            cursor = await db.execute(
                "SELECT * FROM contradictions "
                "WHERE corpus_name = ? AND resolution IS NOT NULL "
                "ORDER BY id",
                (corpus_id,),
            )
        else:
            cursor = await db.execute(
                "SELECT * FROM contradictions WHERE corpus_name = ? ORDER BY id",
                (corpus_id,),
            )

        rows = await cursor.fetchall()
        present = await present_signature_columns(db, "contradictions")
        return [_contradiction_response(r, present) for r in rows]

    finally:
        await db.close()


@router.get("/corpus/{corpus_id}/contradictions/{contradiction_id}")
async def get_contradiction(
    corpus_id: str, contradiction_id: int
) -> ContradictionResponse:
    """Return a single contradiction with full detail."""
    db = await _get_db(corpus_id)
    try:
        cursor = await db.execute(
            "SELECT * FROM contradictions WHERE id = ? AND corpus_name = ?",
            (contradiction_id, corpus_id),
        )
        r = await cursor.fetchone()
        if r is None:
            raise HTTPException(
                status_code=404,
                detail=f"Contradiction {contradiction_id} not found",
            )

        return _contradiction_response(
            r, await present_signature_columns(db, "contradictions")
        )

    finally:
        await db.close()


@router.post("/corpus/{corpus_id}/contradictions/{contradiction_id}/resolve")
async def resolve_contradiction(
    corpus_id: str,
    contradiction_id: int,
    body: ContradictionResolveRequest,
    request: Request,
) -> ContradictionResponse:
    """Resolve a contradiction.

    An optional ``signature`` (signed decision, drain plan U9) is verified first: kind
    ``contradiction_resolve``, target the contradiction ID as a string, verdict the
    resolution, rationale the note, detail ``{"resolved_text": ...}``. The contradiction
    row records the signer. An unknown contradiction answers 404 and consumes no nonce."""
    valid_resolutions = {"keep_both", "prefer_a", "prefer_b", "merge", "jurisdiction"}
    if body.resolution not in valid_resolutions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid resolution. Must be one of: {valid_resolutions}",
        )
    verified = await signing.verify_or_refuse(
        body.signature,
        expected=ExpectedDecision(
            kind=KIND_CONTRADICTION_RESOLVE, corpus=corpus_id, target=str(contradiction_id),
            verdict=body.resolution, rationale=body.note or "",
            detail={"resolved_text": body.resolved_text},
        ),
        policy=signing.policy_or_503(corpus_id),
    )
    cols = signing.signature_columns(verified, signing.operator_handle(request))

    db = await _get_db(corpus_id, writable=True)
    try:
        cursor = await db.execute(
            "SELECT 1 FROM contradictions WHERE id = ? AND corpus_name = ?",
            (contradiction_id, corpus_id),
        )
        if await cursor.fetchone() is None:
            raise HTTPException(
                status_code=404,
                detail=f"Contradiction {contradiction_id} not found",
            )
        now = _now_iso()
        await signing.prepare_write(db, verified, corpus=corpus_id, now_iso=now)
        change = await undo_svc.begin(db, corpus_id, "contradictions")
        await db.execute(
            """
            UPDATE contradictions SET
                resolution = ?,
                resolved_text = ?,
                resolver_note = ?,
                resolved_at = ?,
            """ + signing.set_clause() + """
            WHERE id = ? AND corpus_name = ?
            """,
            (
                body.resolution,
                body.resolved_text,
                body.note or "",
                now,
                *signing.write_args(cols),
                contradiction_id,
                corpus_id,
            ),
        )
        undo_id = await change.record()
        await db.commit()

    finally:
        await db.close()

    answer = await get_contradiction(corpus_id, contradiction_id)
    return answer.model_copy(update={"undo_id": undo_id})


# ---------------------------------------------------------------------------
# Source authority
# ---------------------------------------------------------------------------


@router.get("/corpus/{corpus_id}/source-authority")
async def list_source_authority(corpus_id: str) -> list[dict]:
    """List source files with authority levels."""
    db = await _get_db(corpus_id)
    try:
        cursor = await db.execute(
            "SELECT * FROM source_authority WHERE corpus_name = ? ORDER BY authority_level DESC",
            (corpus_id,),
        )
        rows = await cursor.fetchall()
        return [
            {
                "id": r["id"],
                "source_file": r["source_file"],
                "authority_level": r["authority_level"],
                "author": r["author"],
            }
            for r in rows
        ]

    finally:
        await db.close()


@router.put("/corpus/{corpus_id}/source-authority")
async def upsert_source_authority(
    corpus_id: str, body: SourceAuthorityRequest
) -> dict:
    """Upsert source authority for a file."""
    db = await _get_db(corpus_id, writable=True)
    try:
        await db.execute(
            """
            INSERT INTO source_authority (corpus_name, source_file, authority_level, author)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(corpus_name, source_file) DO UPDATE SET
                authority_level = excluded.authority_level,
                author = excluded.author
            """,
            (corpus_id, body.source_file, body.authority_level, body.author),
        )
        await db.commit()
        return {
            "source_file": body.source_file,
            "authority_level": body.authority_level,
            "author": body.author,
        }

    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


@router.get("/corpus/{corpus_id}/discovery/stats")
async def get_discovery_stats(corpus_id: str) -> DiscoveryStats:
    """Return discovery statistics for a corpus."""
    db = await _get_db(corpus_id)
    try:
        # Total tasks and subtasks
        task_cursor = await db.execute(
            "SELECT COUNT(*) as total, "
            "SUM(CASE WHEN parent_task_id IS NOT NULL THEN 1 ELSE 0 END) as subtasks "
            "FROM task_decisions WHERE corpus_name = ?",
            (corpus_id,),
        )
        task_row = await task_cursor.fetchone()
        total_tasks = task_row["total"] or 0
        total_subtasks = task_row["subtasks"] or 0

        # Total units assigned
        unit_cursor = await db.execute(
            "SELECT COUNT(DISTINCT unit_id) as cnt FROM task_unit_links "
            "WHERE corpus_name = ?",
            (corpus_id,),
        )
        unit_row = await unit_cursor.fetchone()
        total_units_assigned = unit_row["cnt"] or 0

        # Contradictions
        contra_cursor = await db.execute(
            "SELECT COUNT(*) as total, "
            "SUM(CASE WHEN resolution IS NOT NULL THEN 1 ELSE 0 END) as resolved "
            "FROM contradictions WHERE corpus_name = ?",
            (corpus_id,),
        )
        contra_row = await contra_cursor.fetchone()
        contradiction_count = contra_row["total"] or 0
        contradictions_resolved = contra_row["resolved"] or 0

        # Review progress
        review_cursor = await db.execute(
            "SELECT COUNT(*) as reviewed FROM task_decisions "
            "WHERE corpus_name = ? AND status IN ('approved', 'rejected', 'edited')",
            (corpus_id,),
        )
        review_row = await review_cursor.fetchone()
        reviewed = review_row["reviewed"] or 0
        review_pct = (reviewed / total_tasks * 100) if total_tasks > 0 else 0.0

        # Orphan count from extraction data
        from api.main import get_extraction_data

        data = get_extraction_data(corpus_id)
        all_units = data.get("units", [])
        all_unit_ids = {u["id"] for u in all_units}

        assigned_cursor = await db.execute(
            "SELECT DISTINCT unit_id FROM task_unit_links WHERE corpus_name = ?",
            (corpus_id,),
        )
        assigned_rows = await assigned_cursor.fetchall()
        assigned_ids = {r["unit_id"] for r in assigned_rows}
        orphan_count = len(all_unit_ids - assigned_ids)

        # By unit type
        by_unit_type: dict[str, int] = defaultdict(int)
        for u in all_units:
            if u["id"] in assigned_ids:
                by_unit_type[u.get("unit_type", "unknown")] += 1

        # Source coverage
        source_coverage: dict[str, int] = defaultdict(int)
        for u in all_units:
            if u["id"] in assigned_ids:
                source_coverage[u.get("source_file", "unknown")] += 1

        return DiscoveryStats(
            total_tasks=total_tasks,
            total_subtasks=total_subtasks,
            total_units_assigned=total_units_assigned,
            orphan_count=orphan_count,
            contradiction_count=contradiction_count,
            contradictions_resolved=contradictions_resolved,
            review_progress_pct=round(review_pct, 1),
            by_unit_type=dict(by_unit_type),
            source_coverage=dict(source_coverage),
        )

    finally:
        await db.close()
