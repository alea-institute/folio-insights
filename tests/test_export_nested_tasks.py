"""Every export carries each approved task and its units, wherever the task sits in the tree."""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner
from httpx import ASGITransport, AsyncClient

from api import main
from folio_insights.cli import cli
from folio_insights.persistence.review_db import SCHEMA_SQL

# (label, status, parent): an approved task under an unapproved or rejected one, and below that.
TASKS = [
    ("Trial", "unreviewed", None), ("Openings", "approved", "Trial"),
    ("Themes", "edited", "Openings"), ("Appeals", "rejected", None),
    ("Briefs", "approved", "Appeals"), ("Closings", "approved", None),
]
APPROVED = {"Openings", "Themes", "Briefs", "Closings"}
FORMATS = {"owl": "owl", "ttl": "ttl", "jsonld": "jsonld", "html": "html", "md": "md"}


@pytest.fixture()
def corpus(tmp_path: Path) -> Path:
    folder = tmp_path / "trial"
    folder.mkdir()
    with sqlite3.connect(folder / "review.db") as conn:
        conn.executescript(SCHEMA_SQL)
        conn.executemany(
            "INSERT INTO task_decisions (task_id, corpus_name, folio_iri, label, status, "
            "parent_task_id) VALUES (?, 'trial', ?, ?, ?, ?)",
            [(f"id-{label}", f"https://folio.openlegalstandard.org/R{label}", label, status,
              parent and f"id-{parent}") for label, status, parent in TASKS])
        conn.executemany(
            "INSERT INTO task_unit_links (task_id, unit_id, corpus_name) VALUES (?, ?, 'trial')",
            [(f"id-{label}", f"unit-{label}") for label, *_ in TASKS])
    units = [{"id": f"unit-{label}", "text": f"Advice on {label}.", "unit_type": "advice",
              "confidence": 0.9, "source_file": "f"} for label, *_ in TASKS]
    (folder / "extraction.json").write_text(json.dumps({"units": units}), encoding="utf-8")
    main.configure(output_dir=tmp_path)
    return folder


async def exported(folder: Path, how: str) -> dict[str, str]:
    """Format -> the approved-only export's text."""
    if how == "command line":
        answer = await asyncio.to_thread(CliRunner().invoke, cli, [
            "export", "trial", "-o", str(folder.parent), "-f", ",".join(FORMATS), "--no-validate"])
        assert answer.exit_code == 0, answer.output
        names = {"owl": "folio-insights.owl", "ttl": "folio-insights.ttl",
                 "jsonld": "folio-insights.jsonld", "html": "browsable-index.html",
                 "md": "task-hierarchy.md"}
        return {f: (folder / name).read_text(encoding="utf-8") for f, name in names.items()}
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test") as api:
        answer = await api.post(
            "/api/v1/corpus/trial/export/bundle", json={"formats": list(FORMATS)})
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as bundle:
        return {f: bundle.read(f"folio-insights-trial.{f}").decode() for f in FORMATS}


@pytest.mark.parametrize("how", ["bundle", "command line"])
@pytest.mark.parametrize("kind", list(FORMATS))
async def test_an_approved_task_is_exported_whatever_its_parent(
    corpus: Path, how: str, kind: str
) -> None:
    text = (await exported(corpus, how))[kind]
    assert {label for label, *_ in TASKS if f"Advice on {label}." in text} == APPROVED
    assert "Trial" not in text and "Appeals" not in text
    nested = {"md": "  - **Themes**", "html": 'style="padding-left: 28px">Themes'}
    assert nested.get(kind, "") in text  # still under Openings
