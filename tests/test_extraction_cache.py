"""The server shows the extraction that is on disk now, not the one it read first."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

import api.main
from api.main import app


@pytest.fixture
async def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(api.main, "_output_dir", tmp_path)
    monkeypatch.setattr(api.main, "_extraction_data", {})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def write_extraction(output: Path, corpus: str, *unit_ids: str) -> None:
    """What ``folio-insights extract`` leaves behind."""
    (output / corpus).mkdir(exist_ok=True)
    units = [{"id": i, "text": f"Text of {i}", "confidence": 0.9} for i in unit_ids]
    (output / corpus / "extraction.json").write_text(
        json.dumps({"corpus": corpus, "units": units, "total_units": len(units)}), "utf-8"
    )


async def shown(client: AsyncClient, corpus: str) -> list[str]:
    response = await client.get("/api/v1/units", params={"corpus": corpus})
    return [unit["id"] for unit in response.json()]


async def test_a_new_corpus_does_not_show_a_deleted_ones_units(client, tmp_path):
    await client.post("/api/v1/corpora", json={"name": "matter"})
    write_extraction(tmp_path, "matter", "privileged")
    assert await shown(client, "matter") == ["privileged"]
    assert (await client.delete("/api/v1/corpora/matter")).status_code == 204
    await client.post("/api/v1/corpora", json={"name": "matter"})
    assert await shown(client, "matter") == []


async def test_a_run_from_the_command_line_shows_without_a_restart(client, tmp_path):
    assert await shown(client, "matter") == []
    write_extraction(tmp_path, "matter", "first")
    assert await shown(client, "matter") == ["first"]
    write_extraction(tmp_path, "matter", "first", "second")
    assert await shown(client, "matter") == ["first", "second"]


async def test_an_unchanged_extraction_is_read_once(client, tmp_path):
    write_extraction(tmp_path, "matter", "first")
    assert api.main.get_extraction_data("matter") is api.main.get_extraction_data("matter")
