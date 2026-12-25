"""Which tasks an export takes, and reviewers' unit decisions applied to the machine's units."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: Statuses of the tasks an approved-only export takes. Correcting a task's label accepts the task:
#: the task tree marks it as approved, and discovery locks it like an approved one.
APPROVED_TASK_STATUSES = ("approved", "edited")

#: Columns :func:`apply_unit_decisions` reads.
UNIT_DECISIONS_SQL = (
    "SELECT unit_id, status, edited_text FROM review_decisions WHERE corpus_name = ?")


def apply_unit_decisions(
    units: Iterable[dict[str, Any]], decisions: Iterable[Mapping[str, Any] | Any],
    *, drop_rejected: bool,
) -> dict[str, dict[str, Any]]:
    """Units by ID, carrying each reviewer's text; without rejected ones if *drop_rejected*."""
    by_id = {u["id"]: u for u in units}
    for row in decisions:
        unit = by_id.get(row["unit_id"])
        if unit is None:
            continue
        if drop_rejected and row["status"] == "rejected":
            del by_id[row["unit_id"]]
        elif row["edited_text"]:
            by_id[row["unit_id"]] = {**unit, "text": row["edited_text"]}
    return by_id
