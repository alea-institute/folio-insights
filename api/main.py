"""FastAPI backend for folio-insights Review Viewer."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match, Mount, get_route_path
from starlette.types import Scope

from api.auth import CORS_ALLOWED_ORIGINS
from api.corpus_ids import check_corpus_id, require_valid_corpus_ids
from api.db.session import get_db, get_db_read_only
from api.routes import (
    bridge,
    corpus,
    discovery,
    export,
    polysemy,
    processing,
    review,
    shard,
    source,
    timeline,
    tree,
    upload,
    validate,
)

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------


def _embedded_worker_enabled() -> bool:
    import os

    return os.environ.get("FOLIO_INSIGHTS_EMBEDDED_WORKER", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Load extraction data on startup; run the embedded job worker while serving.

    The embedded worker consumes this process's extraction and discovery jobs from the durable
    queue. It is the only worker that can run a job submitted with a per-request API key: the key
    lives in this process's memory. Set ``FOLIO_INSIGHTS_EMBEDDED_WORKER=0`` to serve without it.

    Operator authentication (``api/auth.py``) is validated first: an unknown
    ``FOLIO_INSIGHTS_API_AUTH`` mode or a refused tokens file stops startup instead of serving
    with authentication silently broken.
    """
    from api.auth import check_configuration

    check_configuration()
    load_extraction()
    runtime = None
    if _embedded_worker_enabled():
        from api.services.job_manager import get_runtime

        runtime = get_runtime()
        runtime.start()
    try:
        yield
    finally:
        if runtime is not None:
            await runtime.stop()


# Every route refuses a corpus name that is not a corpus ID (422) before its handler runs, so
# a ``{corpus_id}`` or ``?corpus=`` value can never become a path (``api/corpus_ids.py``).
app = FastAPI(
    title="folio-insights Review Viewer",
    lifespan=lifespan,
    dependencies=[Depends(require_valid_corpus_ids)],
)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe for Railway + Docker HEALTHCHECK."""
    return {"status": "ok"}


app.add_middleware(
    CORSMiddleware,
    # The same list decides which browser origins a tokenless loopback write may come from
    # in loopback-open mode (``api.auth.is_cross_site_request``).
    allow_origins=list(CORS_ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(tree.router, prefix="/api/v1")
app.include_router(review.router, prefix="/api/v1")
app.include_router(source.router, prefix="/api/v1")
app.include_router(corpus.router)
app.include_router(upload.router)
app.include_router(processing.router)
app.include_router(discovery.router)
app.include_router(export.router)
# Phase 11 SHACL-05: POST /validate (pyshacl report for one candidate shard).
app.include_router(validate.router)

# Phase 0 D-09 SSR prototype surfaces — stub payloads feeding Gate 4 (Plan 07).
# Real payloads wire to pyoxigraph in Phase 15.
app.include_router(shard.router)
app.include_router(polysemy.router)
app.include_router(timeline.router)
# folio-enrich bridge (plan U4): /api/bridge/v1 status read contract + optional ingest.
app.include_router(bridge.router)

# ---------------------------------------------------------------------------
# In-memory extraction data store
# ---------------------------------------------------------------------------

_extraction_data: dict[str, dict[str, Any]] = {}
# Which file each entry above came from. Data a test put there has no stamp and stays.
_extraction_stamps: dict[str, tuple[int, ...] | None] = {}
_output_dir: Path = Path("./output")
_default_corpus: str = "default"
# Proposed-class decisions (api/services/proposals.py): the corpus storage root holding
# the proposal ledger (None: $FOLIO_INSIGHTS_CORPUS_ROOT, else ~/.folio-insights/corpora)
# and the human reviewer recorded as decided_by (None: $FOLIO_INSIGHTS_REVIEWER).
_corpus_root: Path | None = None
_reviewer: str | None = None
_UNSET: Any = object()


def configure(
    output_dir: Path | str | None = None,
    corpus_name: str | None = None,
    *,
    corpus_root: Path | str | None = _UNSET,
    reviewer: str | None = _UNSET,
) -> None:
    """Configure the server before startup (used by CLI and tests). ``corpus_root`` and
    ``reviewer`` change only when passed; passing ``None`` clears them (back to the
    environment)."""
    global _output_dir, _default_corpus, _corpus_root, _reviewer
    if output_dir is not None:
        _output_dir = Path(output_dir)
    if corpus_name is not None:
        _default_corpus = corpus_name
    if corpus_root is not _UNSET:
        _corpus_root = None if corpus_root is None else Path(corpus_root)
    if reviewer is not _UNSET:
        _reviewer = reviewer


def load_extraction(corpus: str | None = None) -> dict[str, Any]:
    """Load extraction JSON from disk into memory.

    Returns the loaded data dict. Raises ``HTTPException(422)`` for a name that is not a
    corpus ID (``api/corpus_ids.py``).
    """
    corpus = check_corpus_id(corpus or _default_corpus)
    extraction_path = _output_dir / corpus / "extraction.json"
    # Taken first: a file replaced during the read then counts as changed.
    stamp = _extraction_stamp(corpus)
    if extraction_path.exists():
        data = json.loads(extraction_path.read_text(encoding="utf-8"))
    else:
        data = {"corpus": corpus, "units": [], "total_units": 0}
    _extraction_data[corpus] = data
    _extraction_stamps[corpus] = stamp
    return data


def _extraction_stamp(corpus: str) -> tuple[int, ...] | None:
    """Identify the corpus's ``extraction.json`` as it is now; None if there is none."""
    try:
        stat = (_output_dir / corpus / "extraction.json").stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def get_extraction_data(corpus: str | None = None) -> dict[str, Any]:
    """Return extraction data for *corpus*, reading the file again once it changes: a command
    line run replaces it, and deleting the corpus removes it."""
    corpus = check_corpus_id(corpus or _default_corpus)
    if corpus not in _extraction_data or (
        corpus in _extraction_stamps and _extraction_stamps[corpus] != _extraction_stamp(corpus)
    ):
        load_extraction(corpus)
    return _extraction_data[corpus]


def set_extraction_data(corpus: str, data: dict[str, Any]) -> None:
    """Directly inject extraction data (used by tests)."""
    _extraction_stamps.pop(corpus, None)
    _extraction_data[corpus] = data


async def get_db_for_corpus(
    corpus: str | None = None, *, writable: bool = False,
) -> aiosqlite.Connection:
    """Return an aiosqlite connection to the corpus's ``review.db``.

    Read-only by default: nothing is created, and an absent database reads as empty
    (:func:`api.db.session.get_db_read_only`), so a GET never leaves state behind. A route that
    changes state passes ``writable=True``, which creates the corpus directory, the file and
    its tables when absent. Raises ``HTTPException(422)`` for a name that is not a corpus ID.
    """
    corpus = check_corpus_id(corpus or _default_corpus)
    db_path = _output_dir / corpus / "review.db"
    if not writable:
        return await get_db_read_only(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return await get_db(db_path)


# ---------------------------------------------------------------------------
# Mount SvelteKit build (if available)
# ---------------------------------------------------------------------------


class SPAStaticFiles(StaticFiles):
    """StaticFiles with SPA fallback: serve index.html for unmatched client
    routes (e.g. /tasks, /shards/<id>) so deep links and refreshes work.

    Starlette's StaticFiles raises HTTPException(404) for a missing path, so the
    fallback is implemented by catching that. The /api/* routers are registered
    before this mount, so they match first; a 404 under api/ stays a JSON 404
    (no HTML served to API clients).
    """

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith("api"):
                return await super().get_response("index.html", scope)
            raise


class ViewerMount(Mount):
    """Leave API paths to the API router, including method refusals (405)."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = get_route_path(scope)
        if path == "/health" or path == "/api" or path.startswith("/api/"):
            return Match.NONE, {}
        return super().matches(scope)


_viewer_build = Path(__file__).resolve().parent.parent / "viewer" / "build"
if _viewer_build.is_dir():
    app.router.routes.append(
        ViewerMount("/", SPAStaticFiles(directory=str(_viewer_build), html=True), name="viewer")
    )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def serve(host: str = "127.0.0.1", port: int = 8700) -> None:
    """Start the review viewer server, on loopback unless a host is given (containers pass
    their host explicitly). State-changing routes need an operator token (``api/auth.py``);
    reads are open, so bind beyond loopback only where open reads are acceptable."""
    import uvicorn

    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    serve()
