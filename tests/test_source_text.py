"""Older Word and Outlook exports are not UTF-8; their text must still arrive whole."""
from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from folio_insights.config import Settings
from folio_insights.pipeline.stages.base import InsightsJob
from folio_insights.pipeline.stages.ingestion import IngestionStage

TEXT = "# Discovery\r\n\r\nThe witness\u2019s prior statement \u2014 \u201cbefore\u201d trial \u2014 falls under \u00a7 12.\r\n"
PLAIN = TEXT.replace("\r\n", "\n")


@pytest.fixture
def enrich(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """folio-enrich's registry, reduced to returning the text it is handed."""
    names = ("app", "app.models", "app.models.document", "app.services", "app.services.ingestion",
             "app.services.ingestion.registry")
    for name in names:
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    document = sys.modules["app.models.document"]
    document.DocumentFormat = lambda value: value
    document.DocumentFormat.PDF, document.DocumentFormat.WORD = "pdf", "word"
    document.DocumentInput = SimpleNamespace
    sys.modules["app.services.ingestion.registry"].ingest_with_elements = lambda doc: (doc.content, [])
    monkeypatch.setattr("folio_insights.services.bridge.ingestion_bridge._ensure_folio_enrich_path",
                        lambda: str(tmp_path))


async def ingest(tmp_path: Path, name: str, raw: bytes) -> InsightsJob:
    source = tmp_path / "src"
    source.mkdir()
    (source / name).write_bytes(raw)
    settings = Settings(_env_file=None, output_dir=tmp_path / "out", corpus_name="c")
    return await IngestionStage(settings).execute(InsightsJob(corpus_name="c", source_dir=source))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16", "utf-32"])
async def test_every_common_encoding_gives_the_same_text(
    enrich: None, tmp_path: Path, encoding: str
) -> None:
    job = await ingest(tmp_path, "a.md", TEXT.encode(encoding))
    [data] = job.metadata["ingested"].values()
    assert data["text"] == PLAIN
    assert [(e["element_type"], e["text"]) for e in data["elements"]][0] == ("heading", "Discovery")


async def test_a_declared_encoding_wins(enrich: None, tmp_path: Path) -> None:
    raw = '<meta charset="windows-1251"><p>\u0414\u043e\u0433\u043e\u0432\u043e\u0440</p>'.encode("cp1251")
    job = await ingest(tmp_path, "a.html", raw)
    [data] = job.metadata["ingested"].values()
    assert "\u0414\u043e\u0433\u043e\u0432\u043e\u0440" in data["text"]


@pytest.mark.parametrize("raw", [
    "\u0414\u043e\u0433\u043e\u0432\u043e\u0440 \u0430\u0440\u0435\u043d\u0434\u044b".encode("cp1251"),
    "\u5951\u7d04\u66f8\u306f\u6709\u52b9\u3067\u3059".encode("shift_jis"),
], ids=["cp1251", "shift_jis"])
async def test_an_unknown_encoding_is_reported_not_guessed(
    enrich: None, tmp_path: Path, raw: bytes
) -> None:
    job = await ingest(tmp_path, "a.txt", raw)
    assert not job.metadata["ingested"]
    assert job.metadata["failed_sources"] == {"a.txt": "could not be read (UnknownEncodingError)"}


async def test_utf8_with_one_bad_byte_keeps_the_rest(enrich: None, tmp_path: Path) -> None:
    job = await ingest(tmp_path, "a.txt", TEXT.encode() + b"\xff end")
    [data] = job.metadata["ingested"].values()
    assert data["text"] == PLAIN + "\ufffd end"


async def test_a_csv_saved_by_excel_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FOLIO_INSIGHTS_FOLIO_MAPPER_PATH", str(tmp_path / "none"))
    job = await ingest(tmp_path, "a.csv", "Rule,\u00a7 12 \u2013 witness\u2019s duty\r\n".encode("cp1252"))
    [data] = job.metadata["ingested"].values()
    assert data["text"] == "Rule | \u00a7 12 \u2013 witness\u2019s duty"


async def test_the_source_panel_shows_the_same_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import api.main

    monkeypatch.setattr(api.main, "_output_dir", tmp_path)
    (tmp_path / "a.md").write_bytes(TEXT.encode("cp1252"))
    start = PLAIN.index("\u201cbefore\u201d")
    async with AsyncClient(transport=ASGITransport(app=api.main.app), base_url="http://test") as client:
        answer = (await client.get("/api/v1/source", params={"file": "a.md", "start": start, "end": start + 8})).json()
    assert answer["text"][answer["span_start_in_context"]:answer["span_end_in_context"]] == "\u201cbefore\u201d"
