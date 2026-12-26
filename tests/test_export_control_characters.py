"""A control character in a unit, as a PDF's page break leaves one, must not break the exports."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from rdflib import Graph
from rdflib.namespace import SKOS

from folio_insights.persistence.review_db import SCHEMA_SQL
from folio_insights.services.task_exporter import TaskExporter

TASKS = [{"id": "t", "label": "Cross\x0b", "folio_iri": "https://folio.openlegalstandard.org/R1"}]


def _unit(text: str) -> dict[str, list[dict]]:
    return {"t": [{"id": "u", "text": text, "unit_type": "pitfall", "confidence": 0.9,
                   "source_file": "a\x01.pdf"}]}


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "review.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL)
    conn.close()
    return path


@pytest.mark.parametrize("bad", ["\x0c", "\x00", "\x1f", "\ufffe", "\ud800"])
async def test_every_export_stays_readable(db: Path, bad: str) -> None:
    for _ in range(3):  # the third reads what the first wrote
        rdfxml, turtle, _log = await TaskExporter().export_owl(
            TASKS, _unit(f"Page one.{bad}Page two.\n\u00a7 5 \U0001f600"), [], {"corpus": "c"}, db, db.parent)
        for data, form in ((rdfxml, "xml"), (turtle, "turtle")):
            [text] = Graph().parse(data=data, format=form).objects(None, SKOS.note)
            assert str(text) == "Page one. Page two.\n\u00a7 5 \U0001f600"


async def test_an_unreadable_earlier_export_does_not_stop_the_next(db: Path) -> None:
    """Corpora exported before the fix still hold such a file."""
    for name in ("folio-insights.owl", "folio-insights.owl.prev"):
        (db.parent / name).write_text("<rdf>\x0c</rdf>", encoding="utf-8")
    for _ in range(3):
        _xml, _ttl, changelog = await TaskExporter().export_owl(
            TASKS, _unit("Fine."), [], {"corpus": "c"}, db, db.parent)
        assert changelog
