"""IRI generation and SQLite persistence for FOLIO-compatible identifiers.

Reimplements folio-python's FOLIO.generate_iri() algorithm as a standalone
function to avoid loading the full ~18K-concept ontology on every export.
Persists generated IRIs in an iri_registry table for stability across re-exports.
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

# FOLIO IRI prefix -- matches folio-python's canonical format
FOLIO_IRI_PREFIX = "https://folio.openlegalstandard.org/"


def generate_folio_iri(existing_iris: set[str]) -> str:
    """Generate a FOLIO-compatible IRI using the WebProtege UUID4 algorithm.

    Reimplements folio-python folio/graph.py lines 2147-2166:
      UUID4 -> base64.urlsafe_b64encode -> rstrip("=") -> filter isalnum
      -> prepend FOLIO IRI prefix.

    Args:
        existing_iris: Set of already-used IRIs to check for collisions.

    Returns:
        A unique FOLIO-format IRI string.

    Raises:
        RuntimeError: If unable to generate a unique IRI after 16 attempts.
    """
    for _ in range(16):
        base_value = uuid.uuid4()
        base64_value = "".join(
            c
            for c in base64.urlsafe_b64encode(base_value.bytes)
            .decode("utf-8")
            .rstrip("=")
            if c.isalnum()
        )
        iri = f"{FOLIO_IRI_PREFIX}{base64_value}"
        if iri not in existing_iris:
            return iri
    raise RuntimeError("Failed to generate a unique IRI after 16 attempts.")


class IRIManager:
    """Manage IRI generation and persistence in SQLite.

    Provides stable IRIs across re-exports by persisting them in an
    iri_registry table. Supports deprecation for edited/replaced entities.
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    async def get_or_create_iri(
        self, entity_id: str, entity_type: str, corpus_name: str
    ) -> str:
        """Return the IRI for an entity, creating one if it doesn't exist."""
        return (await self.get_or_create_iris({entity_id: entity_type}, corpus_name))[entity_id]

    async def get_or_create_iris(
        self, entity_types: dict[str, str], corpus_name: str
    ) -> dict[str, str]:
        """Return the IRI of each entity (ID -> type), creating those that don't exist.

        An entity with a non-deprecated IRI in the registry keeps it. The others get a new
        FOLIO-compatible IRI each, persisted together. The registry is read once, not once
        per entity: a corpus may hold thousands.
        """
        async with aiosqlite.connect(str(self._db_path)) as db:
            found = await self._current_iris(db)
            missing = [e for e in entity_types if e not in found]
            if missing:
                # Take the write lock, then look again: another export may have added some.
                await db.execute("BEGIN IMMEDIATE")
                found = await self._current_iris(db)
                used = await self._load_existing_iris(db)
                for entity_id in missing:
                    if entity_id in found:
                        continue
                    found[entity_id] = generate_folio_iri(used)
                    used.add(found[entity_id])
                    await db.execute(
                        "INSERT INTO iri_registry (entity_id, entity_type, iri, corpus_name) "
                        "VALUES (?, ?, ?, ?)",
                        (entity_id, entity_types[entity_id], found[entity_id], corpus_name),
                    )
                await db.commit()
        return {entity_id: found[entity_id] for entity_id in entity_types}

    async def export_iris(
        self, tasks: list[dict], units_by_task: dict[str, list[dict]], corpus_name: str
    ) -> dict[str, str]:
        """The IRI of every task and unit of an export. A task's own FOLIO IRI wins."""
        wanted = {t["id"]: "task" for t in tasks if not t.get("folio_iri")}
        for task in tasks:
            wanted.update((u["id"], "unit") for u in units_by_task.get(task["id"], []))
        return {
            **{t["id"]: t["folio_iri"] for t in tasks if t.get("folio_iri")},
            **await self.get_or_create_iris(wanted, corpus_name),
        }

    async def deprecate_iri(
        self, entity_id: str, new_entity_id: str
    ) -> None:
        """Mark an entity's IRI as deprecated and link to its successor.

        Sets deprecated_at timestamp and superseded_by to the new entity's IRI.
        """
        async with aiosqlite.connect(str(self._db_path)) as db:
            db.row_factory = aiosqlite.Row

            # Find the new entity's IRI
            cursor = await db.execute(
                "SELECT iri FROM iri_registry "
                "WHERE entity_id = ? AND deprecated_at IS NULL",
                (new_entity_id,),
            )
            row = await cursor.fetchone()
            new_iri = row["iri"] if row else None

            now = datetime.now(timezone.utc).isoformat()
            await db.execute(
                "UPDATE iri_registry SET deprecated_at = ?, superseded_by = ? "
                "WHERE entity_id = ? AND deprecated_at IS NULL",
                (now, new_iri, entity_id),
            )
            await db.commit()

    async def load_all_iris(self, corpus_name: str) -> set[str]:
        """Return all non-deprecated IRIs for a corpus."""
        async with aiosqlite.connect(str(self._db_path)) as db:
            cursor = await db.execute(
                "SELECT iri FROM iri_registry "
                "WHERE corpus_name = ? AND deprecated_at IS NULL",
                (corpus_name,),
            )
            rows = await cursor.fetchall()
            return {row[0] for row in rows}

    @staticmethod
    async def _current_iris(db: aiosqlite.Connection) -> dict[str, str]:
        """Entity ID -> its non-deprecated IRI."""
        cursor = await db.execute(
            "SELECT entity_id, iri FROM iri_registry WHERE deprecated_at IS NULL")
        return {row[0]: row[1] for row in await cursor.fetchall()}

    @staticmethod
    async def _load_existing_iris(db: aiosqlite.Connection) -> set[str]:
        """Load all IRIs (across all corpora) for uniqueness checking."""
        cursor = await db.execute("SELECT iri FROM iri_registry")
        rows = await cursor.fetchall()
        return {row[0] for row in rows}
