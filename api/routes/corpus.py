"""Corpus CRUD endpoints: create, list, get, delete, list files."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException

from api.auth import WRITE_GUARD
from api.models.processing import CorpusCreateRequest, CorpusInfo, ProcessingStatus, slugify
from api.services.job_manager import (
    DISCOVER_KIND,
    EXTRACT_KIND,
    get_runtime,
    to_processing_job,
)
from folio_insights.jobs import JobStatus

router = APIRouter(prefix="/api/v1", tags=["corpus"], dependencies=WRITE_GUARD)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _output_dir() -> Path:
    """Lazy import to avoid circular dependency with api.main."""
    from api.main import _output_dir

    return _output_dir


def _corpus_dir(corpus_id: str) -> Path:
    return _output_dir() / corpus_id


def _corpus_meta_path(corpus_id: str) -> Path:
    return _corpus_dir(corpus_id) / "corpus-meta.json"


def _sources_dir(corpus_id: str) -> Path:
    return _corpus_dir(corpus_id) / "sources"


def _source_files(corpus_id: str) -> list[Path]:
    """The corpus's source files. A ZIP keeps its folders, and extraction reads those too.
    Leaves out what macOS adds to a ZIP."""
    sources = _sources_dir(corpus_id)
    return sorted(
        f for f in sources.rglob("*")
        if f.is_file() and not f.name.startswith(".")
        and "__MACOSX" not in f.relative_to(sources).parts
    )


def _digest(path: Path) -> str:
    """The content hash the manifest records (``CorpusDocument.content_hash``)."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _file_results(corpus_id: str) -> dict[str, tuple[str, str | None]]:
    """What the last finished run did with each source: relative name -> (status, reason)."""
    from api.main import get_extraction_data

    corpus = _corpus_dir(corpus_id)
    try:
        manifest = json.loads((corpus / f"corpus-{corpus_id}.json").read_text(encoding="utf-8"))
        ran_at = (corpus / "extraction.json").stat().st_mtime_ns
    except (OSError, ValueError):
        return {}
    prefix = f"{corpus_id}/sources/"
    read = {doc["file_path"].removeprefix(prefix): doc.get("content_hash")
            for doc in manifest["documents"]}
    results: dict[str, tuple[str, str | None]] = {name: ("complete", None) for name in read}
    summary = get_extraction_data(corpus_id).get("summary") or {}
    for name, reason in (summary.get("failed_sources") or {}).items():
        results[name] = ("error", reason)

    def seen(name: str) -> bool:
        """Whether that run saw this very file. One uploaded later is new to it, whatever its
        name, unless the content is the same: a run that finds no change writes nothing."""
        path = _sources_dir(corpus_id) / name
        if not path.is_file():
            return False
        if path.stat().st_mtime_ns <= ran_at:
            return True
        return results[name][0] == "complete" and _digest(path) == read[name]

    return {name: result for name, result in results.items() if seen(name)}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch(iso: object) -> float:
    try:
        return datetime.fromisoformat(str(iso)).timestamp()
    except ValueError:
        return 0.0


def _legacy_status(corpus_id: str, created: float) -> tuple[str | None, str | None]:
    """Status and end time from a pre-queue job file nobody imported (``jobs import-legacy``)."""
    try:
        data = json.loads(
            (_output_dir() / ".jobs" / f"{corpus_id}.json").read_text(encoding="utf-8"))
        status = data.get("status")
    except (OSError, ValueError, AttributeError):
        return None, None
    if _epoch(data.get("updated_at")) < created:
        return None, None
    if status == "completed":
        return "completed", data.get("updated_at")
    # The process that ran an unfinished legacy job is gone, so the import calls it failed too.
    return ("failed", None) if status in ("failed", "pending", "processing") else (None, None)


def _last_output(corpus_id: str) -> tuple[bool, str | None]:
    """Whether the corpus has extraction output, and when its manifest says it was written."""
    cdir = _corpus_dir(corpus_id)
    if not (cdir / "extraction.json").exists():
        return False, None
    try:
        manifest = json.loads((cdir / f"corpus-{corpus_id}.json").read_text(encoding="utf-8"))
        return True, manifest.get("updated_at")
    except (OSError, ValueError, AttributeError):
        return True, None


def _processing_state(corpus_id: str, created_at: str) -> tuple[str, str | None]:
    """The corpus's extraction status and the time of its last finished extraction.

    The durable queue is the record. A job older than the corpus belongs to a deleted corpus of
    the same name.
    """
    created = _epoch(created_at)
    has_output, written_at = _last_output(corpus_id)
    queue = get_runtime().queue
    job = queue.latest_for(EXTRACT_KIND, corpus_id)
    if job is not None and job.created_at >= created:
        view = to_processing_job(queue, job, corpus_id)
        done = view.status is ProcessingStatus.COMPLETED
        return view.status.value, view.updated_at if done else written_at
    status, ended_at = _legacy_status(corpus_id, created)
    if status is not None:
        return status, ended_at or written_at
    return ("completed" if has_output else "not_processed"), written_at


def _read_corpus_info(corpus_id: str) -> CorpusInfo:
    """Read corpus metadata from disk, and its status from the job queue."""
    meta_path = _corpus_meta_path(corpus_id)
    if not meta_path.exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    file_count = len(_source_files(corpus_id))
    processing_status, last_processed = _processing_state(corpus_id, meta["created_at"])

    return CorpusInfo(
        id=meta["id"],
        name=meta["name"],
        file_count=file_count,
        processing_status=processing_status,
        last_processed=last_processed,
        created_at=meta["created_at"],
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/corpora", status_code=201)
async def create_corpus(body: CorpusCreateRequest) -> CorpusInfo:
    """Create a new named corpus."""
    corpus_id = slugify(body.name)
    cdir = _corpus_dir(corpus_id)

    if cdir.exists():
        raise HTTPException(status_code=409, detail=f"Corpus '{corpus_id}' already exists")

    # Create directory structure
    cdir.mkdir(parents=True, exist_ok=True)
    _sources_dir(corpus_id).mkdir(parents=True, exist_ok=True)

    # Write metadata
    now = _now_iso()
    meta = {"id": corpus_id, "name": body.name, "created_at": now}
    _corpus_meta_path(corpus_id).write_text(json.dumps(meta, indent=2), encoding="utf-8")

    return CorpusInfo(id=corpus_id, name=body.name, file_count=0, created_at=now)


@router.get("/corpora")
async def list_corpora() -> list[CorpusInfo]:
    """List all corpora found in the output directory."""
    return await asyncio.to_thread(_list_corpora)


def _list_corpora() -> list[CorpusInfo]:
    output = _output_dir()
    if not output.exists():
        return []

    corpora: list[CorpusInfo] = []
    for entry in sorted(output.iterdir()):
        if entry.is_dir() and (entry / "corpus-meta.json").exists():
            try:
                corpora.append(_read_corpus_info(entry.name))
            except HTTPException:
                continue
    return corpora


@router.get("/corpora/{corpus_id}")
async def get_corpus(corpus_id: str) -> CorpusInfo:
    """Get details for a single corpus."""
    return await asyncio.to_thread(_read_corpus_info, corpus_id)


def _release_jobs(corpus_id: str) -> None:
    """Cancel the corpus's waiting jobs; 409 if one is running.

    A running job writes its output when it ends, which would bring the deleted corpus back. A
    waiting one would later run against a new corpus of the same name.
    """
    runtime = get_runtime()
    jobs = [job for kind in (EXTRACT_KIND, DISCOVER_KIND)
            if (job := runtime.queue.latest_for(kind, corpus_id)) is not None and job.is_active]
    if not any(job.status is JobStatus.RUNNING for job in jobs):
        # A worker may lease a job in between; it then comes back running, with a stop requested.
        jobs = [runtime.queue.request_cancel(job.id) for job in jobs]
        for job in jobs:
            if job.is_terminal:
                runtime.secret_store.discard(job.id)
    running = next((job for job in jobs if job.status is JobStatus.RUNNING), None)
    if running is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Corpus '{corpus_id}' is in use by job {running.id}; cancel it and delete "
                   "the corpus once it stops",
        )


@router.delete("/corpora/{corpus_id}", status_code=204)
async def delete_corpus(corpus_id: str) -> None:
    """Delete a corpus and all its files, and cancel its waiting jobs."""
    cdir = _corpus_dir(corpus_id)
    if not cdir.exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")

    await asyncio.to_thread(_release_jobs, corpus_id)
    shutil.rmtree(cdir)


def _remove_file(corpus_id: str, filename: str) -> None:
    # Only a listed name is removed, so no path leads outside the corpus's sources.
    sources = _sources_dir(corpus_id)
    file = next((f for f in _source_files(corpus_id)
                 if f.relative_to(sources).as_posix() == filename), None)
    if file is None:
        raise HTTPException(status_code=404, detail=f"File '{filename}' not found")
    job = get_runtime().queue.latest_for(EXTRACT_KIND, corpus_id)
    if job is not None and job.status is JobStatus.RUNNING:
        raise HTTPException(
            status_code=409, detail="The corpus is being processed; remove the file once that ends")
    file.unlink()


@router.delete("/corpora/{corpus_id}/files/{filename:path}", status_code=204)
async def remove_corpus_file(corpus_id: str, filename: str) -> None:
    """Remove a source file, named as the file list names it.

    The units read from it stay until the corpus is processed again, which drops them."""
    if not _corpus_meta_path(corpus_id).exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")
    await asyncio.to_thread(_remove_file, corpus_id, filename)


@router.get("/corpora/{corpus_id}/files")
async def list_corpus_files(corpus_id: str) -> list[dict]:
    """List a corpus's source files, and what the last run did with each."""
    meta_path = _corpus_meta_path(corpus_id)
    if not meta_path.exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")

    return await asyncio.to_thread(_list_files, corpus_id)


def _list_files(corpus_id: str) -> list[dict]:
    results = _file_results(corpus_id)
    files = []
    for f in _source_files(corpus_id):
        name = f.relative_to(_sources_dir(corpus_id)).as_posix()
        status, error = results.get(name, ("pending", None))
        files.append({
            "filename": name,
            "size_bytes": f.stat().st_size,
            "format": f.suffix.lstrip(".") or "unknown",
            "status": status,
            "error": error,
        })
    return files
