"""Undo for the reviewer's decisions.

A decision route wraps its writes in :func:`begin` and :meth:`Undoable.record`, which store every
row the decision added, changed, or removed, in the decision's own transaction. :func:`undo` puts
the old rows back, but only while they still are as the decision left them: it never overwrites
what somebody, or a discovery run, did since.

Undone entries stay in ``undo_log``. They are the record of a signed act whose row went away.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

#: The tables a decision on tasks can write. A table this database lacks is skipped.
_TASK_TABLES = ("task_decisions", "task_unit_links", "contradictions", "hierarchy_edits",
                "deleted_task_units", "removed_task_labels")

#: How many decisions of a corpus can be undone.
KEPT = 50

Rows = dict[tuple[str, int], dict[str, Any]]


class UndoConflict(Exception):
    """A row of the decision changed since."""


class UndoUnknown(Exception):
    """No such decision to undo."""


async def _rows(db: Any, corpus: str, tables: Iterable[str], unit_id: str | None = None) -> Rows:
    present = {r[0] for r in await db.execute_fetchall(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    found: Rows = {}
    for table in tables:
        if table not in present:
            continue
        cursor = await db.execute(
            f"SELECT rowid AS _rowid, * FROM {table} WHERE corpus_name = ?"
            + (" AND unit_id = ?" if unit_id else ""),
            (corpus, unit_id) if unit_id else (corpus,))
        columns = [c[0] for c in cursor.description][1:]
        for row in await cursor.fetchall():
            found[table, row[0]] = dict(zip(columns, tuple(row)[1:], strict=True))
    return found


class Undoable:
    """The rows of a corpus before a decision."""

    def __init__(self, db: Any, corpus: str, tables: tuple[str, ...], unit_id: str | None,
                 before: Rows) -> None:
        self._db, self._corpus, self._before = db, corpus, before
        self._tables, self._unit_id = tables, unit_id

    async def record(self) -> int | None:
        """Store what changed since :func:`begin`, for the caller to commit. Its undo ID, or
        ``None`` when nothing changed."""
        after = await _rows(self._db, self._corpus, self._tables, self._unit_id)
        changes = [
            {"table": key[0], "rowid": key[1], "before": self._before.get(key),
             "after": after.get(key)}
            for key in sorted({*self._before, *after})
            if self._before.get(key) != after.get(key)]
        if not changes:
            return None
        cursor = await self._db.execute(
            "INSERT INTO undo_log (corpus_name, changes) VALUES (?, ?)",
            (self._corpus, json.dumps(changes)))
        await self._db.execute(
            "DELETE FROM undo_log WHERE corpus_name = ? AND undone_at IS NULL AND id NOT IN "
            "(SELECT id FROM undo_log WHERE corpus_name = ? AND undone_at IS NULL "
            "ORDER BY id DESC LIMIT ?)", (self._corpus, self._corpus, KEPT))
        return cursor.lastrowid


async def begin(db: Any, corpus: str, *tables: str, unit_id: str | None = None) -> Undoable:
    """Start a decision that writes to ``tables`` (by default every one a decision on tasks can
    touch), and only to rows of ``unit_id`` when given. Holds the write lock from here on, so that
    no other write lands between the two pictures of the rows."""
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    tables = tables or _TASK_TABLES
    return Undoable(db, corpus, tables, unit_id, await _rows(db, corpus, tables, unit_id))


async def undo(db: Any, corpus: str, undo_id: int, *, now: str, operator: str | None) -> None:
    """Put back the rows of one decision, all or none, and commit."""
    await db.execute("BEGIN IMMEDIATE")
    try:
        cursor = await db.execute(
            "SELECT changes FROM undo_log WHERE id = ? AND corpus_name = ? AND undone_at IS NULL",
            (undo_id, corpus))
        entry = await cursor.fetchone()
        if entry is None:
            raise UndoUnknown
        changes = json.loads(entry[0])
        current = await _rows(db, corpus, {c["table"] for c in changes})
        if any(current.get((c["table"], c["rowid"])) != c["after"] for c in changes):
            raise UndoConflict
        for c in changes:
            await db.execute(f"DELETE FROM {c['table']} WHERE rowid = ?", (c["rowid"],))
        for c in changes:
            if c["before"] is not None:
                columns = ["rowid", *(k for k in c["before"] if k != "id")]
                await db.execute(
                    f"INSERT INTO {c['table']} ({', '.join(columns)}) "
                    f"VALUES ({', '.join('?' * len(columns))})",
                    (c["rowid"], *(v for k, v in c["before"].items() if k != "id")))
        await db.execute("UPDATE undo_log SET undone_at = ?, undone_by = ? WHERE id = ?",
                         (now, operator, undo_id))
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
