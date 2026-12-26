"""Review database schema and discovery persistence (``review.db``, SQLite).

This is the single schema of record for the reviewer database. ``api/db/models.py``
re-exports ``SCHEMA_SQL`` so the API layer and the CLI pipeline never drift, and both
the CLI ``discover`` command (through the discovery orchestrator) and the API discovery
runner persist through ``persist_discovery``. Before this, the CLI wrote JSON but no
``review.db``, so ``export`` found no tasks (B4).

``review.db`` stays a per-corpus SQLite file in the corpus output directory. It holds
mutable reviewer state (statuses, edited labels, notes) that the API routes update in
place, which the append-only Phase 13 corpus journal is not designed to hold; moving it
there would be a separate migration.

Exception: proposed-class decisions. The ``proposed_class_decisions`` table is read-only
legacy. Proposal decisions live in the append-only proposal ledger of the corpus storage
root (``folio_insights.proposals``), which the API route writes and reads. No code writes
the legacy table, and nothing drops it. Its rows reach the ledger only through the explicit
import ``scripts/apply_approvals.py import-legacy`` (``folio_insights.proposals.legacy``),
never on startup; ``read_legacy_proposed_class_rows`` reads them without opening the
database for writing.

``LEGACY_READ_ONLY_TRIGGERS_SQL`` makes the database itself refuse every INSERT, UPDATE and
DELETE on the legacy table. It is installed only where installing it rewrites nothing that
already exists: in a review.db this code creates (``apply_schema(..., new_file=True)``), and
by the explicit ``seal_legacy_proposed_class_table`` (``import-legacy --seal``). Opening an
existing review.db never writes it, so a read-only file still opens and a tracked
review.db is not rewritten by being read.

Signed decisions (drain plan U9, R16). The decision tables (``DECISION_TABLES``:
``review_decisions``, ``task_decisions``, and the ``contradictions`` resolutions and
``hierarchy_edits`` records of reviewer edits) record who authored each decision:
``decided_by`` (the handle a signers file maps the signer to), ``signer_did``,
``decision_signature`` (the signed decision, JSON), ``signature_verified`` (1 only for a
cryptographically valid signature, 0 for an unsigned decision), ``signer_registered`` (1
only when a signers file listed the signer DID; always 0 without one) and ``operator``
(the authenticated API operator who submitted it). ``decision_nonces`` records every
signer nonce a decision consumed, so a signed decision can be recorded once. The migration
(``ensure_decision_signature_schema``) only adds nullable or defaulted columns and a table,
so it is backwards compatible; it is atomic across connections (``BEGIN IMMEDIATE`` with
the column check repeated inside) and runs on the WRITE paths only (and in a database this
code creates): opening an existing review.db still writes nothing, and the read paths ask
``present_signature_columns`` which of the new columns exist before selecting them.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ANNOTATION_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS annotations (
        annotation_id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        source_id TEXT NOT NULL,
        source_sha256 TEXT NOT NULL,
        genre TEXT NOT NULL,
        run_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        tag_id TEXT,
        partition TEXT NOT NULL CHECK (partition IN
            ('tuning', 'evaluation-candidate', 'held-out', 'retired')),
        split_id TEXT,
        author_kind TEXT NOT NULL CHECK (author_kind IN ('judge', 'human')),
        author_identity TEXT NOT NULL,
        action TEXT NOT NULL,
        verdict TEXT NOT NULL CHECK (verdict IN ('correct', 'wrong', 'uncertain')),
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        supersedes_annotation_id TEXT UNIQUE REFERENCES annotations(annotation_id),
        span_start INTEGER,
        span_end INTEGER,
        CHECK (partition NOT IN ('held-out', 'retired') OR split_id IS NOT NULL)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_annotation_target ON annotations(run_id, item_id, tag_id)",
    """CREATE TABLE IF NOT EXISTS annotation_split_retirements (
        split_id TEXT PRIMARY KEY,
        author_kind TEXT NOT NULL CHECK (author_kind = 'human'),
        author_identity TEXT NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS anchor_verifications (
        verification_id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        genre TEXT NOT NULL,
        anchor_set_id TEXT NOT NULL,
        anchor_sha256 TEXT NOT NULL,
        gold_revision TEXT NOT NULL,
        annotation_ids TEXT NOT NULL,
        author_kind TEXT NOT NULL CHECK (author_kind = 'human'),
        author_identity TEXT NOT NULL CHECK (author_identity = 'damien'),
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE VIEW IF NOT EXISTS tag_verdicts AS
        SELECT a.* FROM annotations AS a
        WHERE a.tag_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM annotations AS newer
            WHERE newer.supersedes_annotation_id = a.annotation_id
        )""",
    *(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()}
        BEFORE {operation} ON {table}
        BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"""
      for table in ("annotations", "annotation_split_retirements", "anchor_verifications")
      for operation in ("UPDATE", "DELETE")),
)
ANNOTATION_SCHEMA_SQL = ";\n".join(ANNOTATION_SCHEMA_STATEMENTS) + ";\n"

SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS review_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id TEXT NOT NULL UNIQUE,
    corpus_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unreviewed',
    edited_text TEXT,
    original_text TEXT,
    reviewer_note TEXT DEFAULT '',
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS proposed_class_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_label TEXT NOT NULL,
    corpus_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer_note TEXT DEFAULT '',
    reviewed_at TEXT,
    UNIQUE(concept_label, corpus_name)
);

CREATE INDEX IF NOT EXISTS idx_review_corpus ON review_decisions(corpus_name);
CREATE INDEX IF NOT EXISTS idx_review_status ON review_decisions(status);

CREATE TABLE IF NOT EXISTS task_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL UNIQUE,
    corpus_name TEXT NOT NULL,
    folio_iri TEXT,
    label TEXT NOT NULL,
    parent_task_id TEXT,
    status TEXT NOT NULL DEFAULT 'unreviewed',
    is_procedural INTEGER DEFAULT 0,
    canonical_order INTEGER,
    is_manual INTEGER DEFAULT 0,
    edited_label TEXT,
    reviewer_note TEXT DEFAULT '',
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS task_unit_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    corpus_name TEXT NOT NULL,
    is_canonical INTEGER DEFAULT 0,
    assignment_source TEXT DEFAULT 'discovery',
    confidence REAL DEFAULT 0.0,
    reviewed INTEGER DEFAULT 0,
    UNIQUE(task_id, unit_id)
);

CREATE TABLE IF NOT EXISTS deleted_task_units (
    corpus_name TEXT NOT NULL,
    task_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    PRIMARY KEY (corpus_name, task_id, unit_id)
);

CREATE TABLE IF NOT EXISTS removed_task_labels (
    corpus_name TEXT NOT NULL,
    task_id TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (corpus_name, task_id, label)
);

CREATE TABLE IF NOT EXISTS hierarchy_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    corpus_name TEXT NOT NULL,
    edit_type TEXT NOT NULL,
    source_task_id TEXT,
    target_task_id TEXT,
    detail TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS contradictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    unit_id_a TEXT NOT NULL,
    unit_id_b TEXT NOT NULL,
    corpus_name TEXT NOT NULL,
    nli_score REAL,
    contradiction_type TEXT DEFAULT 'full',
    resolution TEXT,
    resolved_text TEXT,
    resolver_note TEXT DEFAULT '',
    resolved_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(unit_id_a, unit_id_b, task_id)
);

CREATE TABLE IF NOT EXISTS undo_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    corpus_name TEXT NOT NULL,
    changes TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    undone_at TEXT,
    undone_by TEXT
);

CREATE TABLE IF NOT EXISTS source_authority (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    corpus_name TEXT NOT NULL,
    source_file TEXT NOT NULL,
    authority_level INTEGER DEFAULT 5,
    author TEXT DEFAULT '',
    UNIQUE(corpus_name, source_file)
);

CREATE TABLE IF NOT EXISTS iri_registry (
    entity_id TEXT NOT NULL UNIQUE,
    entity_type TEXT NOT NULL,
    iri TEXT NOT NULL UNIQUE,
    corpus_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    deprecated_at TEXT,
    superseded_by TEXT
);

CREATE INDEX IF NOT EXISTS idx_task_corpus ON task_decisions(corpus_name);
CREATE INDEX IF NOT EXISTS idx_task_status ON task_decisions(status);
CREATE INDEX IF NOT EXISTS idx_task_parent ON task_decisions(parent_task_id);
CREATE INDEX IF NOT EXISTS idx_tul_task ON task_unit_links(task_id);
CREATE INDEX IF NOT EXISTS idx_tul_unit ON task_unit_links(unit_id);
CREATE INDEX IF NOT EXISTS idx_contradiction_task ON contradictions(task_id);
CREATE INDEX IF NOT EXISTS idx_iri_entity ON iri_registry(entity_id);
CREATE INDEX IF NOT EXISTS idx_iri_iri ON iri_registry(iri);
""" + ANNOTATION_SCHEMA_SQL


async def keep_removed_labels(db: Any, corpus_name: str, task_id: str) -> None:
    """Keep both labels of a task about to go: the source names it by one of them, and an ID
    from before IDs were stable does not follow from the label."""
    for column in ("edited_label", "label"):
        await db.execute(
            "INSERT OR IGNORE INTO removed_task_labels (corpus_name, task_id, label) "
            f"SELECT corpus_name, task_id, {column} FROM task_decisions "
            f"WHERE task_id = ? AND corpus_name = ? AND COALESCE({column}, '') != ''",
            (task_id, corpus_name))


async def ensure_annotation_schema(db: Any) -> None:
    """Add annotation storage on write, without touching legacy decision rows.

    Serialize concurrent migrations and honor a caller's existing transaction.
    Reads never call this; use execute rather than executescript to retain atomicity.
    """
    owns_transaction = not getattr(db, "in_transaction", False)
    if owns_transaction:
        await db.execute("BEGIN IMMEDIATE")
    try:
        for statement in ANNOTATION_SCHEMA_STATEMENTS:
            await db.execute(statement)
        if owns_transaction:
            await db.commit()
    except BaseException:
        if owns_transaction and getattr(db, "in_transaction", False):
            await db.rollback()
        raise


async def persist_discovery(db_path: Path, corpus_name: str, job: Any) -> None:
    """Persist discovered tasks, task-unit links and contradictions to ``review.db``.

    Creates the database and schema when absent. Re-runs upsert: only machine-owned
    columns change, so a reviewer's ``status``, ``edited_label`` and notes survive
    (``ON CONFLICT ... DO UPDATE``). Tasks and links that an earlier run wrote, this run did
    not find and nobody touched are removed (:func:`_remove_stale`). A run takes a while, so
    what a reviewer decided, moved, merged or deleted meanwhile wins over what it found.
    ``job`` exposes ``task_hierarchy`` (``tasks`` and ``task_unit_links``) and
    ``contradictions``.
    """
    import aiosqlite

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not db_path.exists()

    async with aiosqlite.connect(str(db_path)) as db:
        await apply_schema(db, new_file=new_file)

        # One transaction from the first read, so no reviewer's edit falls in between.
        await db.execute("BEGIN IMMEDIATE")
        parent_of_gone, merged = await _gone_tasks(db, corpus_name, job)
        links: dict[str, list[str]] = {}
        refused: set[tuple[str, str]] = set()
        # No heading or cluster claims these: a link to one says only that the task was nearest.
        strays = set(job.task_hierarchy.orphan_unit_ids) if job.task_hierarchy else set()

        if job.task_hierarchy:
            for task in job.task_hierarchy.tasks:
                if task.id in parent_of_gone:
                    continue
                parent = parent_of_gone.get(task.parent_task_id, task.parent_task_id)
                await db.execute(
                    """
                    INSERT INTO task_decisions
                        (task_id, corpus_name, folio_iri, label, parent_task_id,
                         is_procedural, canonical_order, is_manual)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET
                        folio_iri = excluded.folio_iri,
                        label = excluded.label,
                        parent_task_id = CASE
                            WHEN status != 'unreviewed' OR task_id IN (
                                SELECT source_task_id FROM hierarchy_edits
                                WHERE corpus_name = excluded.corpus_name AND edit_type = 'move')
                            THEN parent_task_id ELSE excluded.parent_task_id END,
                        is_procedural = excluded.is_procedural,
                        canonical_order = excluded.canonical_order,
                        updated_at = datetime('now')
                    """,
                    (
                        task.id,
                        corpus_name,
                        task.folio_iri,
                        # An edited task shows the reviewer's label; this column is the machine's.
                        task.metadata.get("machine_label") or task.label,
                        parent if parent != task.id else None,
                        int(task.is_procedural),
                        task.canonical_order,
                        int(task.is_manual),
                    ),
                )

            for found_id, unit_ids in job.task_hierarchy.task_unit_links.items():
                if (task_id := merged.get(found_id, found_id)) not in parent_of_gone:
                    links.setdefault(task_id, []).extend(unit_ids)
                else:  # deleted while the run was going
                    await db.executemany(
                        "INSERT OR IGNORE INTO deleted_task_units (corpus_name, task_id, unit_id) "
                        "VALUES (?, ?, ?)", [(corpus_name, task_id, uid) for uid in unit_ids])
            # A delete made during the run also bars the strays the run gave to another task, and
            # so does a decision on the task that holds them. A task that held one keeps it.
            barred = strays & {row[0] for row in await db.execute_fetchall(
                "SELECT unit_id FROM deleted_task_units WHERE corpus_name = ?", (corpus_name,))}
            held = {tuple(row) for row in await db.execute_fetchall(
                "SELECT task_id, unit_id FROM task_unit_links WHERE corpus_name = ?",
                (corpus_name,))}
            late = await _decided_during_run(db, corpus_name, job)
            barred |= strays & {uid for task_id, uid in held if task_id in late}
            refused = {(task_id, uid) for task_id, unit_ids in links.items()
                       for uid in unit_ids if uid in barred} - held
            links = {task_id: [uid for uid in unit_ids if (task_id, uid) not in refused]
                     for task_id, unit_ids in links.items()}
            for task_id, unit_ids in links.items():
                for uid in unit_ids:
                    await db.execute(
                        """
                        INSERT INTO task_unit_links
                            (task_id, unit_id, corpus_name, assignment_source)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(task_id, unit_id) DO UPDATE SET
                            assignment_source = excluded.assignment_source
                        WHERE assignment_source IN ('discovery', 'orphan')
                        """,
                        (task_id, uid, corpus_name, "orphan" if uid in strays else "discovery"),
                    )
            await _remove_stale(db, corpus_name, job, links, set(parent_of_gone), late)

        for c in job.contradictions:
            if (task_id := merged.get(c.task_id, c.task_id)) in parent_of_gone:
                continue
            if refused & {(task_id, c.unit_id_a), (task_id, c.unit_id_b)}:
                continue
            await db.execute(
                """
                INSERT INTO contradictions
                    (task_id, unit_id_a, unit_id_b, corpus_name, nli_score,
                     contradiction_type)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(unit_id_a, unit_id_b, task_id) DO UPDATE SET
                    nli_score = excluded.nli_score,
                    contradiction_type = excluded.contradiction_type
                """,
                (
                    task_id,
                    c.unit_id_a,
                    c.unit_id_b,
                    corpus_name,
                    c.nli_score,
                    c.contradiction_type,
                ),
            )

        await db.commit()

    logger.info("Persisted discovery results to review.db for corpus '%s'", corpus_name)


async def recover_removed_labels(db_path: Path, corpus_name: str, discovery_json: Path) -> None:
    """Store the labels of tasks merged away before merges kept them.

    The last run's ``discovery.json`` still names those tasks. Call this before the next run
    replaces that file. Without such a merge, nothing is written. A merge whose label the file
    cannot give is logged: the next run may return its task. The message names no path.
    """
    import aiosqlite

    if not db_path.exists():
        return
    async with aiosqlite.connect(str(db_path)) as db:
        tables = {r[0] for r in await db.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"task_decisions", "hierarchy_edits"} <= tables:
            return
        kept = {r[0] for r in await db.execute_fetchall(
            "SELECT task_id FROM removed_task_labels WHERE corpus_name = ?", (corpus_name,))
        } if "removed_task_labels" in tables else set()
        missing = {r[0] for r in await db.execute_fetchall(
            "SELECT source_task_id FROM hierarchy_edits WHERE corpus_name = ? "
            "AND edit_type = 'merge' AND source_task_id NOT IN (SELECT task_id FROM task_decisions)",
            (corpus_name,))} - kept
        if not missing:
            return
        found: list[tuple[str, str, str]] = []
        why = "comes from another run"
        try:
            hierarchy = json.loads(discovery_json.read_text(encoding="utf-8"))["task_hierarchy"]
            found = [(corpus_name, task["id"], label) for task in hierarchy["tasks"]
                     if task["id"] in missing
                     for label in (task["label"], task["metadata"].get("machine_label")) if label]
        except FileNotFoundError:
            why = "is missing"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            why = "cannot be read"
        if lost := missing - {task_id for _corpus, task_id, _label in found}:
            logger.warning(
                "discovery.json of corpus '%s' %s; older merges that may come undone: %d",
                corpus_name, why, len(lost))
        if found:
            await apply_schema(db, new_file=False)
            await db.executemany(
                "INSERT OR IGNORE INTO removed_task_labels (corpus_name, task_id, label) "
                "VALUES (?, ?, ?)", found)
            await db.commit()


async def _gone_tasks(
    db: Any, corpus_name: str, job: Any
) -> tuple[dict[str, str | None], dict[str, str]]:
    """Tasks a reviewer merged away or deleted, some maybe while the run was going.

    Returns the task that now holds each one's subtasks (``None``: they are top level), and for
    a merged one the task that took its units.
    """
    stored = {row[0] for row in await db.execute_fetchall(
        "SELECT task_id FROM task_decisions WHERE corpus_name = ?", (corpus_name,))}
    into: dict[str, str | None] = {  # the last edit of a task counts
        source: target if kind == "merge" else None
        for source, target, kind in await db.execute_fetchall(
            "SELECT source_task_id, target_task_id, edit_type FROM hierarchy_edits "
            "WHERE corpus_name = ? AND edit_type IN ('merge', 'delete') "
            "AND source_task_id IS NOT NULL ORDER BY id", (corpus_name,))
        if source not in stored}
    found_parent = {t.id: t.parent_task_id for t in job.task_hierarchy.tasks} \
        if job.task_hierarchy else {}

    parents: dict[str, str | None] = {}
    merged: dict[str, str] = {}
    for task_id in into:
        at: str | None = task_id
        only_merges, seen = True, set()
        while at in into and at not in seen:
            seen.add(at)
            only_merges &= into[at] is not None
            at = into[at] or found_parent.get(at)
        parents[task_id] = None if at in seen else at
        if only_merges and at is not None and at not in seen:
            merged[task_id] = at
    return parents, merged


async def _task_rows(db: Any, corpus_name: str) -> list[tuple[str, str | None, int]]:
    """Every stored task: its ID, its parent, and whether no reviewer touched it."""
    return list(await db.execute_fetchall(
        "SELECT task_id, parent_task_id, status = 'unreviewed' AND NOT is_manual "
        "AND COALESCE(edited_label, '') = '' AND COALESCE(reviewer_note, '') = '' "
        "AND task_id NOT IN (SELECT source_task_id FROM hierarchy_edits WHERE corpus_name = ? "
        "AND edit_type = 'move' AND source_task_id IS NOT NULL) "
        "AND task_id NOT IN (SELECT target_task_id FROM hierarchy_edits WHERE corpus_name = ? "
        "AND edit_type = 'merge' AND target_task_id IS NOT NULL) "
        "FROM task_decisions WHERE corpus_name = ?", (corpus_name,) * 3))


async def _decided_during_run(db: Any, corpus_name: str, job: Any) -> set[str]:
    """Tasks a reviewer touched that the run took for untouched ones."""
    respected = set((getattr(job, "metadata", None) or {}).get("locked_task_ids", []))
    return {task_id for task_id, _parent, untouched in await _task_rows(db, corpus_name)
            if not untouched} - respected


async def _remove_stale(
    db: Any, corpus_name: str, job: Any, task_links: dict[str, list[str]], gone_ids: set[str],
    late: set[str],
) -> None:
    """Drop an earlier run's rows that this run did not produce and no reviewer touched.

    A task stays when it is decided, manual, edited, noted, moved, the target of a merge, or
    above a task that stays.
    Links go when they are the machine's own and the run did not make them, or the unit no
    longer exists. A task decided during the run (``late``) keeps the units it was decided with.
    Unresolved contradictions go with their task or units.
    """
    found = {t.id for t in job.task_hierarchy.tasks} - gone_ids
    rows = await _task_rows(db, corpus_name)
    parent = {task_id: parent_id for task_id, parent_id, _untouched in rows}
    keep: set[str] = set()
    for task_id, _parent, untouched in rows:
        at = task_id if task_id in found or not untouched else None
        while at is not None and at in parent and at not in keep:
            keep.add(at)
            at = parent[at]
    gone = [(t, corpus_name) for t in parent if t not in keep]
    await db.executemany("DELETE FROM task_decisions WHERE task_id = ? AND corpus_name = ?", gone)

    linked = {(t, u) for t, units in task_links.items() for u in units}
    units = {u.id for u in getattr(job, "knowledge_units", ())}
    links = await db.execute_fetchall(
        "SELECT id, task_id, unit_id FROM task_unit_links WHERE corpus_name = ? "
        "AND assignment_source IN ('discovery', 'orphan') AND NOT reviewed", (corpus_name,))
    await db.executemany("DELETE FROM task_unit_links WHERE id = ?", [
        (link_id,) for link_id, task_id, unit_id in links
        if task_id not in keep or (units and unit_id not in units)
        or (task_id not in late and (task_id, unit_id) not in linked)])
    disputes = await db.execute_fetchall(
        "SELECT id, task_id, unit_id_a, unit_id_b FROM contradictions "
        "WHERE corpus_name = ? AND resolution IS NULL", (corpus_name,))
    await db.executemany("DELETE FROM contradictions WHERE id = ?", [
        (row_id,) for row_id, task_id, a, b in disputes
        if task_id not in keep or (units and not {a, b} <= units)])


LEGACY_READ_ONLY_TRIGGERS_SQL = """\
-- Read-only legacy: proposed-class decisions live in the proposal ledger (see module doc).
CREATE TRIGGER IF NOT EXISTS proposed_class_decisions_read_only_insert
BEFORE INSERT ON proposed_class_decisions
BEGIN
    SELECT RAISE(ABORT, 'proposed_class_decisions is read-only legacy; proposal decisions live in the proposal ledger');
END;
CREATE TRIGGER IF NOT EXISTS proposed_class_decisions_read_only_update
BEFORE UPDATE ON proposed_class_decisions
BEGIN
    SELECT RAISE(ABORT, 'proposed_class_decisions is read-only legacy; proposal decisions live in the proposal ledger');
END;
CREATE TRIGGER IF NOT EXISTS proposed_class_decisions_read_only_delete
BEFORE DELETE ON proposed_class_decisions
BEGIN
    SELECT RAISE(ABORT, 'proposed_class_decisions is read-only legacy; proposal decisions live in the proposal ledger');
END;
"""


async def apply_schema(db: Any, *, new_file: bool) -> None:
    """Create the review.db tables (``SCHEMA_SQL``, a no-op on an existing database) and,
    in a database this call's caller just created, the legacy read-only triggers and the
    signed-decision columns."""
    await db.executescript(SCHEMA_SQL)
    if new_file:
        await db.executescript(LEGACY_READ_ONLY_TRIGGERS_SQL)
        await ensure_decision_signature_schema(db)
        await db.commit()


#: Tables whose rows are review decisions, and the signed-decision columns each gains.
DECISION_TABLES = ("review_decisions", "task_decisions", "contradictions", "hierarchy_edits")
DECISION_SIGNATURE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("decided_by", "TEXT"),
    ("signer_did", "TEXT"),
    ("decision_signature", "TEXT"),
    ("signature_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("signer_registered", "INTEGER NOT NULL DEFAULT 0"),
    ("operator", "TEXT"),
)

DECISION_NONCES_SQL = """\
CREATE TABLE IF NOT EXISTS decision_nonces (
    signer_did TEXT NOT NULL,
    nonce TEXT NOT NULL,
    body_hash TEXT NOT NULL UNIQUE,
    corpus_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    used_at TEXT NOT NULL,
    PRIMARY KEY (signer_did, nonce)
);
"""


class DecisionNonceReused(Exception):
    """A signer nonce (or the same signed body) was already consumed in this review.db."""


async def _columns(db: Any, table: str) -> set[str]:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    return {row[1] for row in await cursor.fetchall()}


async def present_signature_columns(db: Any, table: str) -> tuple[str, ...]:
    """The signed-decision columns ``table`` already has, in ``DECISION_SIGNATURE_COLUMNS``
    order. Read paths select only these (an absent column reads as its default: ``None``
    or 0), so reading never migrates and a partly migrated database still reads."""
    if table not in DECISION_TABLES:
        raise ValueError(f"{table!r} is not a decision table")
    have = await _columns(db, table)
    return tuple(name for name, _ in DECISION_SIGNATURE_COLUMNS if name in have)


async def decision_signature_columns(db: Any, table: str) -> bool:
    """Whether ``table`` already has every signed-decision column (read paths use this
    or ``present_signature_columns`` instead of migrating, so reading never writes)."""
    present = await present_signature_columns(db, table)
    return len(present) == len(DECISION_SIGNATURE_COLUMNS)


async def _signature_schema_missing(db: Any) -> bool:
    for table in DECISION_TABLES:
        if not await decision_signature_columns(db, table):
            return True
    cursor = await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decision_nonces'"
    )
    return await cursor.fetchone() is None


async def _add_missing_signature_schema(db: Any) -> None:
    import sqlite3

    for table in DECISION_TABLES:
        have = await _columns(db, table)
        for name, decl in DECISION_SIGNATURE_COLUMNS:
            if name in have:
                continue
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
            except sqlite3.OperationalError:
                # Another writer added it first (a connection outside this transaction
                # discipline). Anything else is a real failure.
                if name not in await _columns(db, table):
                    raise
    # ``execute``, not ``executescript``: the latter would COMMIT an open transaction first.
    await db.execute(DECISION_NONCES_SQL)


async def ensure_decision_signature_schema(db: Any) -> None:
    """Add the signed-decision columns and the ``decision_nonces`` table where missing.

    Idempotent, additive (nullable or defaulted columns only, so existing rows read as
    unsigned, ``signature_verified = 0``) and atomic across connections:

    * When nothing is missing it writes nothing and opens no transaction.
    * Otherwise, on a connection with no open transaction, it takes ``BEGIN IMMEDIATE``
      (the database write lock, waiting on the busy timeout for a concurrent writer),
      repeats the column check inside, adds only what is still missing and COMMITs. A
      second connection migrating at the same time waits, then finds nothing to add.
      The migration is committed on its own, before the caller's decision write: it is
      additive, so committing it even when that write later rolls back is harmless.
    * Inside a transaction the caller already opened (which holds the write lock once
      it has written), it migrates within that transaction and leaves committing to
      the caller.

    A duplicate-column error from a writer outside this discipline is tolerated when the
    column now exists."""
    if not await _signature_schema_missing(db):
        return
    if getattr(db, "in_transaction", False):
        await _add_missing_signature_schema(db)
        return
    await db.execute("BEGIN IMMEDIATE")
    try:
        if await _signature_schema_missing(db):
            await _add_missing_signature_schema(db)
        await db.commit()
    except BaseException:
        if getattr(db, "in_transaction", False):
            await db.rollback()
        raise


async def claim_decision_nonce(
    db: Any,
    *,
    signer_did: str,
    nonce: str,
    body_hash: str,
    corpus_name: str,
    kind: str,
    target: str,
    used_at: str,
) -> None:
    """Consume a signer nonce inside the caller's transaction, or raise
    ``DecisionNonceReused`` when this signer's nonce (or this exact signed body) was
    already used. The caller rolls back on that error, so nothing is written."""
    import sqlite3

    try:
        await db.execute(
            "INSERT INTO decision_nonces (signer_did, nonce, body_hash, corpus_name, kind, "
            "target, used_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (signer_did, nonce, body_hash, corpus_name, kind, target, used_at),
        )
    except sqlite3.IntegrityError:
        raise DecisionNonceReused(
            "this signed decision's nonce was already used; a signed decision can be "
            "recorded once"
        ) from None


def seal_legacy_proposed_class_table(db_path: Path) -> bool:
    """Install the read-only triggers on the legacy table of an existing review.db.

    Explicit and idempotent. Returns ``True`` when triggers were added, ``False`` when the
    database already had them or has no legacy table. Raises ``FileNotFoundError`` for a
    missing file (it never creates one) and ``sqlite3.Error`` for a read-only database."""
    import sqlite3

    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"no review database at {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        if "proposed_class_decisions" not in names:
            return False
        wanted = {
            "proposed_class_decisions_read_only_insert",
            "proposed_class_decisions_read_only_update",
            "proposed_class_decisions_read_only_delete",
        }
        if wanted <= names:
            return False
        conn.executescript(LEGACY_READ_ONLY_TRIGGERS_SQL)
        conn.commit()
        return True
    finally:
        conn.close()


LEGACY_PROPOSED_CLASS_COLUMNS = (
    "id", "concept_label", "corpus_name", "status", "reviewer_note", "reviewed_at",
)


def read_legacy_proposed_class_rows(db_path: Path) -> list[dict[str, Any]]:
    """Every row of the legacy ``proposed_class_decisions`` table, ordered by ``id``.

    The database is opened read-only (``mode=ro``), so reading never creates the file,
    the table or the read-only triggers. A missing file raises ``FileNotFoundError``;
    a database without the table returns no rows.
    """
    import sqlite3

    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"no review database at {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'proposed_class_decisions'"
        ).fetchone()
        if exists is None:
            return []
        cursor = conn.execute(
            f"SELECT {', '.join(LEGACY_PROPOSED_CLASS_COLUMNS)} "
            "FROM proposed_class_decisions ORDER BY id"
        )
        return [dict(zip(LEGACY_PROPOSED_CLASS_COLUMNS, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


__all__ = [
    "ANNOTATION_SCHEMA_SQL",
    "DECISION_NONCES_SQL",
    "DECISION_SIGNATURE_COLUMNS",
    "DECISION_TABLES",
    "DecisionNonceReused",
    "LEGACY_PROPOSED_CLASS_COLUMNS",
    "LEGACY_READ_ONLY_TRIGGERS_SQL",
    "SCHEMA_SQL",
    "apply_schema",
    "claim_decision_nonce",
    "decision_signature_columns",
    "present_signature_columns",
    "ensure_decision_signature_schema",
    "ensure_annotation_schema",
    "persist_discovery",
    "read_legacy_proposed_class_rows",
    "seal_legacy_proposed_class_table",
]
