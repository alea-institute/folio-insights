"""File upload endpoint with ZIP extraction and path traversal protection."""

from __future__ import annotations

import lzma
import re
import shutil
import tempfile
import zipfile
import zlib
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from api.auth import WRITE_GUARD
from folio_insights.atomic_write import replacing
from folio_insights.pipeline.stages.ingestion import SUPPORTED_EXTENSIONS as _READABLE

router = APIRouter(prefix="/api/v1", tags=["upload"], dependencies=WRITE_GUARD)

# Supported individual file extensions (the ingestion stage's, less the old .doc)
SUPPORTED_EXTENSIONS: set[str] = {
    ".md", ".txt", ".docx", ".pdf", ".html", ".htm", ".rtf",
    ".eml", ".msg", ".xml", ".csv", ".xlsx", ".tsv", ".wpd",
}

# ZIP archives are also accepted (extracted server-side)
_ARCHIVE_EXTENSIONS: set[str] = {".zip"}

# Files an operating system or an office program leaves in a folder; the viewer's list.
_CLUTTER = re.compile(r"\.|~\$|thumbs\.db$|desktop\.ini$", re.IGNORECASE)

_ALL_ACCEPTED: set[str] = SUPPORTED_EXTENSIONS | _ARCHIVE_EXTENSIONS


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _output_dir() -> Path:
    """Lazy import to avoid circular dependency with api.main."""
    from api.main import _output_dir

    return _output_dir


def _corpus_meta_path(corpus_id: str) -> Path:
    return _output_dir() / corpus_id / "corpus-meta.json"


def _sources_dir(corpus_id: str) -> Path:
    return _output_dir() / corpus_id / "sources"


class _Destinations:
    """Where one request will write. Every path is claimed, and checked, before the first write."""

    def __init__(self, sources: Path) -> None:
        self.sources = sources
        self._root = sources.resolve()
        self._files: set[Path] = set()
        self._folders: set[Path] = set()

    def claim(self, name: str, escape_detail: str) -> Path:
        """Return the path for ``name``, or raise HTTPException(400) if it cannot be written."""
        target = self.sources / name
        resolved = target.resolve()
        if Path(name).is_absolute() or not resolved.is_relative_to(self._root):
            raise HTTPException(status_code=400, detail=escape_detail)
        folders = {p for p in resolved.parents if p != self._root and p.is_relative_to(self._root)}
        try:
            blocked = (
                resolved == self._root or resolved.is_dir()
                or any(p.exists() and not p.is_dir() for p in folders)
            )
        except OSError:  # a name the file system cannot hold
            blocked = True
        if blocked or resolved in self._folders or folders & self._files:
            raise HTTPException(status_code=400, detail=f"Cannot store a file at: {name}")
        self._files.add(resolved)
        self._folders |= folders
        return target


def _check_zip(
    zip_path: Path, destinations: _Destinations
) -> list[tuple[zipfile.ZipInfo, Path]]:
    """Return each entry with its destination, after checking the whole archive.

    Raises HTTPException(400) if any entry attempts path traversal, cannot be stored, or cannot
    be read back intact.
    """
    unreadable = HTTPException(status_code=400, detail="Not a readable ZIP archive")
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            entries = [
                (info, destinations.claim(
                    info.filename, f"Zip entry escapes target directory: {info.filename}"))
                for info in zf.infolist()
                # Skip directories and macOS metadata
                if not info.is_dir() and not info.filename.startswith("__MACOSX")
            ]
            damaged = zf.testzip()
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, RuntimeError) as exc:
        # RuntimeError covers an encrypted entry and an unsupported compression method.
        raise unreadable from exc
    except OSError as exc:
        if exc.errno is not None:  # a real I/O failure; damaged bzip2 data carries no errno
            raise
        raise unreadable from exc
    if damaged is not None:
        raise HTTPException(status_code=400, detail=f"Damaged ZIP entry: {damaged}")
    return entries


def _extract_zip(
    zip_path: Path, entries: list[tuple[zipfile.ZipInfo, Path]]
) -> tuple[list[dict], list[str]]:
    """Write the entries, of those ``_check_zip`` accepted, that extraction can read.

    Returns each one's filename and size, and the names of the others: stored, those would
    stay in the file list as "pending" for good. Clutter is left out unnamed, whatever its
    extension: the file list hides ".notes.md", yet extraction would read it."""
    entries = [(info, target) for info, target in entries if not _CLUTTER.match(target.name)]
    skipped = [target.name for _, target in entries if target.suffix.lower() not in _READABLE]
    entries = [(info, target) for info, target in entries if target.suffix.lower() in _READABLE]
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info, target in entries:
            # Ensure parent directory exists (for nested ZIP entries)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, replacing(target, binary=True) as dst:
                shutil.copyfileobj(src, dst)
    return [{"filename": target.name, "size": info.file_size} for info, target in entries], skipped


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post("/corpus/{corpus_id}/upload")
async def upload_files(
    corpus_id: str,
    files: list[UploadFile] = File(...),
) -> dict:
    """Upload one or more files to a corpus.

    Accepts individual files in 14 supported formats plus ZIP archives.
    ZIP archives are extracted server-side with path traversal protection.

    ``skipped`` names the files in them that extraction cannot read.
    """
    # Validate corpus exists
    if not _corpus_meta_path(corpus_id).exists():
        raise HTTPException(status_code=404, detail=f"Corpus '{corpus_id}' not found")

    sources = _sources_dir(corpus_id)
    sources.mkdir(parents=True, exist_ok=True)

    # Validate file extensions upfront
    rejected: list[str] = []
    for f in files:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in _ALL_ACCEPTED:
            rejected.append(f.filename or "(unnamed)")

    if rejected:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format(s): {', '.join(rejected)}",
        )

    # Check every file and archive in the request before writing any, so that a rejected request
    # changes no source.
    destinations = _Destinations(sources)
    uploaded: list[dict] = []
    skipped: list[str] = []
    with tempfile.TemporaryDirectory() as staging:
        archives: dict[int, tuple[Path, list[tuple[zipfile.ZipInfo, Path]]]] = {}
        targets: dict[int, Path] = {}
        for i, f in enumerate(files):
            filename = f.filename or "unnamed"
            if Path(filename).suffix.lower() in _ARCHIVE_EXTENSIONS:
                staged = Path(staging) / f"{i}.zip"
                with open(staged, "wb") as tmp:
                    shutil.copyfileobj(f.file, tmp)
                archives[i] = staged, _check_zip(staged, destinations)
                continue
            # Multipart filenames are names, not caller-controlled paths.
            if filename in {".", ".."} or "/" in filename or "\\" in filename:
                raise HTTPException(status_code=400, detail="Invalid upload filename")
            targets[i] = destinations.claim(filename, "Upload escapes sources directory")

        for i, f in enumerate(files):
            if i in archives:
                stored, left_out = _extract_zip(*archives[i])
                uploaded.extend(stored)
                skipped.extend(left_out)
                continue
            dest = targets[i]
            with replacing(dest, binary=True) as out:
                shutil.copyfileobj(f.file, out)
            uploaded.append({"filename": dest.name, "size": dest.stat().st_size})

    return {"uploaded": uploaded, "count": len(uploaded), "skipped": skipped}
