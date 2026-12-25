"""What earlier discovery runs and reviewers left in ``review.db``, for the next run to respect.

Without it a run knows only approved and edited tasks, gives everything else a new ID, and so
returns rejected, merged and deleted tasks to the review queue.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field

from folio_insights.models.task import DiscoveredTask

_DELETED_PREFIX = "Deleted task: "


def label_key(label: str) -> str:
    """The form in which two labels name the same task."""
    return unicodedata.normalize("NFC", label).lower().strip()


def task_id_for(corpus_name: str, label: str) -> str:
    """A task's ID: the same corpus and label give the same ID on every run and machine."""
    return str(uuid5(NAMESPACE_URL, f"folio-insights-task:{corpus_name}:{label_key(label)}"))


class PriorDecisions(BaseModel):
    """Stored tasks and reviewer edits of one corpus."""

    #: Approved and edited tasks: later stages must not change them.
    locked: list[DiscoveredTask] = Field(default_factory=list)
    #: Other tasks a reviewer shaped: rejected, moved, or the target of a merge. They stay in the
    #: corpus when the source drops their heading, and keep each unit no other heading claims.
    shaped: list[DiscoveredTask] = Field(default_factory=list)
    #: Label key -> ID of every stored task a run may find again.
    known: dict[str, str] = Field(default_factory=dict)
    rejected: list[str] = Field(default_factory=list)
    deleted_ids: list[str] = Field(default_factory=list)
    deleted_labels: list[str] = Field(default_factory=list)
    #: Units that were linked to a task when it was deleted.
    deleted_unit_ids: list[str] = Field(default_factory=list)
    #: Label key -> ID of a task that was deleted or merged away.
    removed: dict[str, str] = Field(default_factory=dict)
    #: ID of a merged-away task -> ID of the task it went into.
    merged: dict[str, str] = Field(default_factory=dict)
    #: Task ID -> the parent it keeps: a reviewer moved it there, or rejected it there.
    moved: dict[str, str] = Field(default_factory=dict)
    #: ID of a locked or shaped task -> units linked to it.
    links: dict[str, list[str]] = Field(default_factory=dict)

    def decisions(self) -> dict:
        """The reviewer's part only, in a stable form: what makes a finished run out of date."""
        return {
            "locked": sorted((t.model_dump(mode="json") for t in self.locked),
                             key=lambda t: t["id"]),
            "rejected": sorted(self.rejected),
            "deleted": [sorted(self.deleted_ids), sorted(self.deleted_labels)],
            "merged": self.merged,
            "moved": self.moved,
        }

    def id_for(self, corpus_name: str, label: str) -> str:
        """The ID a task with this label has, or had before a reviewer removed it."""
        key = label_key(label)
        return self.known.get(key) or self.removed.get(key) or task_id_for(corpus_name, key)

    def merge_target(self, task_id: str) -> str:
        """Follow merges to the task that now stands for ``task_id``."""
        seen = {task_id}
        while (target := self.merged.get(task_id)) and target not in seen:
            seen.add(target)
            task_id = target
        return task_id

    def is_deleted(self, task_id: str, label: str) -> bool:
        key = label_key(label)
        return task_id in self.deleted_ids or (
            key in self.deleted_labels and key not in self.known)


async def load_prior_decisions(db_path: Path | None, corpus_name: str) -> PriorDecisions:
    """Read ``review.db``; empty when it does not exist yet."""
    prior = PriorDecisions()
    if db_path is None or not db_path.exists():
        return prior

    import aiosqlite

    async with aiosqlite.connect(str(db_path)) as db:
        db.row_factory = aiosqlite.Row
        tables = {r[0] for r in await db.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "task_decisions" not in tables:
            return prior
        rows = list(await db.execute_fetchall(
            "SELECT * FROM task_decisions WHERE corpus_name = ? "
            "ORDER BY status = 'unreviewed', id", (corpus_name,)))  # a decided row wins a label
        edits = [] if "hierarchy_edits" not in tables else list(await db.execute_fetchall(
            "SELECT edit_type, source_task_id, target_task_id, detail FROM hierarchy_edits "
            "WHERE corpus_name = ? ORDER BY id", (corpus_name,)))
        deleted_units = [] if "deleted_task_units" not in tables else list(
            await db.execute_fetchall(
                "SELECT DISTINCT unit_id FROM deleted_task_units WHERE corpus_name = ? "
                "ORDER BY unit_id", (corpus_name,)))
        removed = [] if "removed_task_labels" not in tables else list(await db.execute_fetchall(
            "SELECT task_id, label FROM removed_task_labels WHERE corpus_name = ? ORDER BY rowid",
            (corpus_name,)))
        links = [] if "task_unit_links" not in tables else list(await db.execute_fetchall(
            "SELECT task_id, unit_id FROM task_unit_links WHERE corpus_name = ? ORDER BY id",
            (corpus_name,)))

    prior.deleted_unit_ids = [row["unit_id"] for row in deleted_units]
    stored = {row["task_id"]: row for row in rows}
    prior.removed = {label_key(row["label"]): row["task_id"] for row in removed
                     if row["task_id"] not in stored}
    findable = [r for r in rows if r["status"] != "unreviewed" or not r["is_manual"]]
    for column in ("label", "edited_label"):
        for row in findable:
            if row[column]:
                prior.known.setdefault(label_key(row[column]), row["task_id"])
    touched = {edit["source_task_id"] if edit["edit_type"] == "move" else edit["target_task_id"]
               for edit in edits if edit["edit_type"] in ("move", "merge")}
    for row in rows:
        if row["status"] == "rejected":
            prior.rejected.append(row["task_id"])
            if row["parent_task_id"] in stored:
                prior.moved[row["task_id"]] = row["parent_task_id"]
        if row["status"] != "unreviewed" or row["task_id"] in touched:
            group = prior.locked if row["status"] in ("approved", "edited") else prior.shaped
            group.append(DiscoveredTask(
                id=row["task_id"],
                label=row["edited_label"] or row["label"],
                folio_iri=row["folio_iri"],
                parent_task_id=row["parent_task_id"],
                is_procedural=bool(row["is_procedural"]),
                canonical_order=row["canonical_order"],
                is_manual=bool(row["is_manual"]),
                review_status=row["status"],
                metadata={"machine_label": row["label"]},
            ))
            prior.links[row["task_id"]] = []
    for edit in edits:
        source, target = edit["source_task_id"], edit["target_task_id"]
        if edit["edit_type"] == "delete" and source not in stored:
            prior.deleted_ids.append(source)
            if (detail := edit["detail"] or "").startswith(_DELETED_PREFIX):
                prior.deleted_labels.append(label_key(detail.removeprefix(_DELETED_PREFIX)))
        elif edit["edit_type"] == "merge" and target and source not in stored:
            prior.merged[source] = target
        elif edit["edit_type"] == "move" and source in stored and stored[source]["parent_task_id"]:
            prior.moved[source] = stored[source]["parent_task_id"]
    for link in links:
        if link["task_id"] in prior.links:
            prior.links[link["task_id"]].append(link["unit_id"])
    return prior
