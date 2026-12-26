"""Integration tests for corpus CRUD API endpoints."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

import pytest
from httpx import ASGITransport, AsyncClient

from api import main as api_main
from api.main import app
from api.services.job_manager import get_runtime, reset_runtime
from folio_insights.jobs import JobStatus


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def configure_tmp_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the API at a temporary directory for each test."""
    # Deleting a corpus reads the job queue; never this machine's own.
    monkeypatch.setenv("FOLIO_INSIGHTS_QUEUE_DB", str(tmp_path / ".queue" / "jobs.sqlite3"))
    reset_runtime()
    api_main.configure(output_dir=tmp_path)
    yield tmp_path
    reset_runtime()


@pytest.fixture()
async def client():
    """Async HTTPX test client."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_create_corpus(client: AsyncClient):
    """POST /api/v1/corpora creates a new corpus and returns 201."""
    resp = await client.post("/api/v1/corpora", json={"name": "Test Corpus"})
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"] == "test-corpus"
    assert data["name"] == "Test Corpus"
    assert data["file_count"] == 0
    assert "created_at" in data


async def test_create_duplicate_corpus(client: AsyncClient):
    """POST /api/v1/corpora with an existing name returns 409."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})
    resp = await client.post("/api/v1/corpora", json={"name": "Test Corpus"})
    assert resp.status_code == 409


async def test_list_corpora(client: AsyncClient):
    """GET /api/v1/corpora returns all created corpora."""
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    await client.post("/api/v1/corpora", json={"name": "Beta"})

    resp = await client.get("/api/v1/corpora")
    assert resp.status_code == 200
    data = resp.json()
    ids = [c["id"] for c in data]
    assert "alpha" in ids
    assert "beta" in ids


async def test_get_corpus(client: AsyncClient):
    """GET /api/v1/corpora/{id} returns corpus details."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})

    resp = await client.get("/api/v1/corpora/test-corpus")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == "test-corpus"
    assert data["name"] == "Test Corpus"


async def test_get_nonexistent_corpus(client: AsyncClient):
    """GET /api/v1/corpora/{id} returns 404 for unknown corpus."""
    resp = await client.get("/api/v1/corpora/nope")
    assert resp.status_code == 404


async def test_list_files_empty(client: AsyncClient):
    """GET /api/v1/corpora/{id}/files returns empty list for new corpus."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})

    resp = await client.get("/api/v1/corpora/test-corpus/files")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_files_with_content(client: AsyncClient, configure_tmp_output: Path):
    """GET /api/v1/corpora/{id}/files returns uploaded files."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})

    # Manually place a file in the sources directory
    sources = configure_tmp_output / "test-corpus" / "sources"
    (sources / "example.md").write_text("# Hello")

    resp = await client.get("/api/v1/corpora/test-corpus/files")
    assert resp.status_code == 200
    files = resp.json()
    assert len(files) == 1
    assert files[0]["filename"] == "example.md"
    assert files[0]["format"] == "md"
    assert files[0]["size_bytes"] > 0


async def test_delete_corpus(client: AsyncClient, configure_tmp_output: Path):
    """DELETE /api/v1/corpora/{id} removes the corpus directory."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})

    resp = await client.delete("/api/v1/corpora/test-corpus")
    assert resp.status_code == 204

    # Verify gone from listing
    listing = await client.get("/api/v1/corpora")
    assert len(listing.json()) == 0

    # Verify directory removed
    assert not (configure_tmp_output / "test-corpus").exists()


async def test_delete_nonexistent_corpus(client: AsyncClient):
    """DELETE /api/v1/corpora/{id} returns 404 for unknown corpus."""
    resp = await client.delete("/api/v1/corpora/nope")
    assert resp.status_code == 404


async def test_slugify_special_characters(client: AsyncClient):
    """Corpus names with special characters are properly slugified."""
    resp = await client.post("/api/v1/corpora", json={"name": "My Test & Corpus! (v2)"})
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"] == "my-test-corpus-v2"


# ---------------------------------------------------------------------------
# Processing status comes from the durable job queue
# ---------------------------------------------------------------------------


async def _status(client: AsyncClient) -> tuple[str, str | None]:
    listed = (await client.get("/api/v1/corpora")).json()[0]
    assert (await client.get("/api/v1/corpora/alpha")).json() == listed
    return listed["processing_status"], listed["last_processed"]


def _enqueue(status: JobStatus = JobStatus.QUEUED):
    queue = get_runtime().queue
    job, _created = queue.enqueue("extract", corpus_id="alpha", status=status, max_attempts=1)
    return queue, job


def _write_output(corpus_dir: Path, written_at: str) -> None:
    (corpus_dir / "extraction.json").write_text('{"units": []}')
    (corpus_dir / "corpus-alpha.json").write_text(json.dumps(
        {"name": "alpha", "documents": [], "created_at": written_at, "updated_at": written_at}))


async def test_status_follows_a_job_through_the_queue(client: AsyncClient):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    assert await _status(client) == ("not_processed", None)

    queue, _job = _enqueue()
    assert (await _status(client))[0] == "pending"
    lease = queue.lease("worker")
    assert (await _status(client))[0] == "processing"
    queue.complete(lease, {"total_units": 1})
    status, last_processed = await _status(client)
    assert status == "completed" and last_processed is not None


async def test_status_shows_a_failed_run_and_keeps_the_last_good_date(
    client: AsyncClient, configure_tmp_output: Path
):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    written = "2099-01-02T00:00:00+00:00"
    _write_output(configure_tmp_output / "alpha", written)
    assert await _status(client) == ("completed", written)

    queue, _job = _enqueue()
    queue.fail(queue.lease("worker"), "boom", retry=False)
    assert await _status(client) == ("failed", written)


@pytest.mark.parametrize("status", ["needs_credentials", "cancelled"])
async def test_status_shows_a_paused_or_cancelled_job(client: AsyncClient, status: str):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    queue, job = _enqueue(JobStatus.NEEDS_CREDENTIALS)
    if status == "cancelled":
        queue.request_cancel(job.id)
    assert (await _status(client))[0] == status


async def test_a_recreated_corpus_does_not_inherit_the_old_ones_job(client: AsyncClient):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    queue, _job = _enqueue()
    queue.complete(queue.lease("worker"), {"total_units": 1})
    assert (await client.delete("/api/v1/corpora/alpha")).status_code == 204

    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    assert await _status(client) == ("not_processed", None)


@pytest.mark.parametrize(("legacy", "expected"),
                         [("completed", "completed"), ("failed", "failed"),
                          ("processing", "failed"), ("pending", "failed")])
async def test_a_pre_queue_job_file_still_counts_until_a_job_runs(
    client: AsyncClient, configure_tmp_output: Path, legacy: str, expected: str
):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    jobs = configure_tmp_output / ".jobs"
    jobs.mkdir()
    (jobs / "alpha.json").write_text(json.dumps(
        {"status": legacy, "updated_at": "2099-01-02T00:00:00+00:00"}))
    assert (await _status(client))[0] == expected

    _enqueue()
    assert (await _status(client))[0] == "pending"


async def test_files_in_folders_are_counted_and_listed(client: AsyncClient, configure_tmp_output: Path):
    """A ZIP keeps its folders, and extraction reads the files in them."""
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})
    sources = configure_tmp_output / "test-corpus" / "sources"
    for name in ("top.md", "exhibits/a.md", "__MACOSX/exhibits/._a.md", "exhibits/.DS_Store"):
        (sources / name).parent.mkdir(parents=True, exist_ok=True)
        (sources / name).write_text("x")
    files = (await client.get("/api/v1/corpora/test-corpus/files")).json()
    assert [f["filename"] for f in files] == ["exhibits/a.md", "top.md"]
    assert (await client.get("/api/v1/corpora/test-corpus")).json()["file_count"] == 2


async def test_files_say_what_the_last_run_did(client: AsyncClient, configure_tmp_output: Path):
    await client.post("/api/v1/corpora", json={"name": "Test Corpus"})
    corpus = configure_tmp_output / "test-corpus"
    for name in ("read.md", "scan.pdf", "changed.md", "new.md"):
        (corpus / "sources" / name).write_text("x")
    documents = [{"file_path": f"test-corpus/sources/{n}"} for n in ("read.md", "changed.md", "gone.md")]
    (corpus / "corpus-test-corpus.json").write_text(json.dumps({"documents": documents}))
    extraction = corpus / "extraction.json"
    extraction.write_text(json.dumps(
        {"units": [], "summary": {"failed_sources": {"scan.pdf": "no text could be read"}}}))
    ran_at = extraction.stat().st_mtime
    os.utime(corpus / "sources" / "changed.md", (ran_at + 5, ran_at + 5))
    api_main.load_extraction("test-corpus")

    files = (await client.get("/api/v1/corpora/test-corpus/files")).json()

    assert {f["filename"]: (f["status"], f["error"]) for f in files} == {
        "read.md": ("complete", None), "scan.pdf": ("error", "no text could be read"),
        "changed.md": ("pending", None), "new.md": ("pending", None),
    }


async def test_an_identical_file_uploaded_again_still_counts_as_processed(
    client: AsyncClient, configure_tmp_output: Path
):
    """The next run finds nothing changed and writes nothing, so it could never clear "pending"."""
    from folio_insights.config import Settings
    from folio_insights.pipeline.orchestrator import PipelineOrchestrator
    from folio_insights.pipeline.stages.ingestion import IngestionStage

    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    corpus = configure_tmp_output / "alpha"

    async def upload(text: str) -> str:
        sent = await client.post("/api/v1/corpus/alpha/upload", files={"files": ("a.xml", text.encode())})
        assert sent.status_code == 200
        later = (corpus / "extraction.json").stat().st_mtime + 5 if ran else None
        if later:
            os.utime(corpus / "sources" / "a.xml", (later, later))
        (file,) = (await client.get("/api/v1/corpora/alpha/files")).json()
        return file["status"]

    ran = False
    assert await upload("<r>One</r>") == "pending"
    settings = Settings(_env_file=None, output_dir=configure_tmp_output, corpus_name="alpha")
    await PipelineOrchestrator(settings, stages=[IngestionStage(settings)]).run(corpus / "sources", "alpha")
    ran = True
    assert await upload("<r>One</r>") == "complete"
    assert await upload("<r>Two</r>") == "pending"


async def test_remove_a_source_file(client: AsyncClient, configure_tmp_output: Path):
    await client.post("/api/v1/corpora", json={"name": "Alpha"})
    corpus = configure_tmp_output / "alpha"
    names = ["a.md", "smith & co/notes #1.md", "smith & co/b.md"]
    (corpus / "sources" / "smith & co").mkdir()
    for name in names:
        (corpus / "sources" / name).write_text("Text.")

    async def remove(name: str) -> int:
        return (await client.delete(f"/api/v1/corpora/alpha/files/{quote(name)}")).status_code

    async def listed() -> list[str]:
        return [f["filename"] for f in (await client.get("/api/v1/corpora/alpha/files")).json()]

    # Only a listed file goes: no folder, no hidden file, nothing outside the sources
    (corpus / "sources" / ".hidden").write_text("x")
    for name in ("none.md", "smith & co", ".hidden", "../corpus-meta.json", "%2e%2e/corpus-meta.json",
                 str(corpus / "corpus-meta.json")):
        assert await remove(name) == 404
    assert (corpus / "corpus-meta.json").exists() and (corpus / "sources" / ".hidden").exists()
    assert sorted(await listed()) == sorted(names)

    queue, _job = _enqueue()
    lease = queue.lease("worker")
    assert await remove("a.md") == 409  # the run may be reading it
    queue.complete(lease, {"total_units": 1})
    assert await remove(names[1]) == 204
    assert await listed() == ["a.md", "smith & co/b.md"]
    assert (await client.get("/api/v1/corpora/alpha")).json()["file_count"] == 2
    assert await remove(names[1]) == 404
    assert (await client.delete("/api/v1/corpora/none/files/a.md")).status_code == 404
