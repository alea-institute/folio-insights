"""The changelog compares an export with the last one that differs from it."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from folio_insights.persistence.review_db import SCHEMA_SQL
from folio_insights.services.task_exporter import TaskExporter


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "review.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL)
    conn.close()
    return path


async def _changelog(db: Path, *labels: str) -> list[str]:
    """Export these tasks; what the changelog says, less its date."""
    tasks = [{"id": label, "label": label, "folio_iri": f"https://folio.openlegalstandard.org/R{label}"}
             for label in labels]
    _xml, _ttl, text = await TaskExporter().export_owl(tasks, {}, [], {"corpus": "c"}, db, db.parent)
    assert text and text == (db.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if not line.startswith("- Date")]


async def test_each_export_is_compared_with_the_one_before(db: Path) -> None:
    assert "- First export" in await _changelog(db, "A")
    second = await _changelog(db, "A", "B")
    assert "- Previous export: yes" in second
    assert "| Task classes | 1 | 0 | 0 | 1 |" in second
    third = await _changelog(db, "B", "C")
    assert "| Task classes | 1 | 1 | 0 | 1 |" in third


async def test_a_repeated_export_says_the_same_again(db: Path) -> None:
    """The viewer exports, validates, and downloads: three exports of one state."""
    for labels in (("A",), ("A", "B"), ("B",)):
        said = [await _changelog(db, *labels) for _ in range(3)]
        assert said[0] == said[1] == said[2]
    assert "| Task classes | 0 | 1 | 0 | 1 |" in said[2]
