"""Snapshot and restore of a storage root (Phase 13 U4, KTD5).

A snapshot is a directory holding:

* ``journal.sqlite3`` — an online copy of the authoritative journal taken
  with aiosqlite ``Connection.backup`` (SQLite's backup API: a consistent
  point-in-time copy, every row byte-for-byte, op_ids included);
* ``projection.oxigraph`` — a RocksDB backup of the projection (optional;
  ``include_projection=False`` snapshots the journal only and a restore then
  rebuilds the projection from it);
* ``snapshot.json`` — the manifest: per corpus (the union of journal and
  proposal-ledger corpora) the journal head, the payload sha256 of the head
  row and row counts, the same three for the proposal ledger, plus the projection
  watermarks, schema and adapter versions, the TBox digest, the sha256 of
  the copied journal file and the sha256 of every projection backup file.

Ordering: the projection lock is held while both copies are taken, so the
projection cannot advance during the snapshot, and the journal copy is
taken AFTER the projection copy. The journal only grows, so every corpus's
projection watermark is at or below its journal head in the snapshot; a
restore replays the difference (and the watermark digest check rebuilds a
projection that does not match).

Restore goes into a NEW destination only. It is assembled in a hidden
sibling directory, checked, and only then renamed into place with a
no-replace rename:

* the journal copy's sha256, SQLite integrity check, schema version, heads
  and head-row digests against the manifest;
* by DEFAULT the projection is REBUILT from that journal
  (``rebuild_projection=True``); the snapshot's projection is used only on
  request, and then only after every file's sha256 matches the manifest
  (symlinks and unlisted or missing files are refused);
* a full open and catch-up of every corpus.

What these checks establish is consistency with the manifest. The manifest
itself is NOT authenticated (unsigned): someone who can rewrite the
snapshot directory can rewrite ``snapshot.json`` to match. Keep snapshots
where only the operator can write; rebuilding the projection from the
journal (the default) at least never serves RDF that the journal does not
produce.

An interrupted or failed restore never creates the destination and never
writes to the snapshot or to any live storage root; at worst it leaves a
``.<dest>.restoring-*`` directory that is safe to delete.

Snapshots, restores and their destinations are refused inside the served
output directory; nothing here reads credentials.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

from folio_insights import __version__
from folio_insights.storage._paths import inside_served_output, rename_noreplace
from folio_insights.storage.errors import StorageError
from folio_insights.storage.journal import (
    JOURNAL_FILENAME,
    JOURNAL_SCHEMA_VERSION,
    PROPOSAL_LEDGER_SCHEMA_VERSION,
)
from folio_insights.storage.projection import (
    PROJECTION_ADAPTER_VERSION,
    PROJECTION_DIRNAME,
    ProjectionHandle,
    ProjectionLock,
)

SNAPSHOT_MANIFEST = "snapshot.json"
SNAPSHOT_FORMAT = "folio-insights/storage-snapshot/v1"


class SnapshotError(StorageError):
    """A snapshot could not be taken, or does not verify."""


class RestoreRefused(ValueError):
    """The restore destination is not a new, separate location."""


@dataclass(frozen=True)
class SnapshotResult:
    path: Path
    manifest: dict[str, Any]


@dataclass(frozen=True)
class RestoreResult:
    path: Path
    corpora: dict[str, int]
    projection: str  # "restored" or "rebuilt"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _has_proposal_ledger(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'proposal_ledger'"
    ).fetchone() is not None


def _journal_summary(path: Path) -> dict[str, dict[str, Any]]:
    """Per-corpus heads, head-row digests and row counts of a closed journal.

    Covers the union of corpora in the shard/governance journal and in the
    proposal ledger. A corpus present in only one table reports head ``-1``,
    digest ``None`` and zero rows for the other.
    """
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        out: dict[str, dict[str, Any]] = {}
        journal = {
            corpus: (int(head), int(count), int(governance or 0))
            for corpus, head, count, governance in conn.execute(
                "SELECT corpus, MAX(position), COUNT(*), "
                "SUM(kind = 'governance') FROM journal GROUP BY corpus"
            )
        }
        ledger: dict[str, tuple[int, int]] = {}
        if _has_proposal_ledger(conn):
            ledger = {
                corpus: (int(head), int(count))
                for corpus, head, count in conn.execute(
                    "SELECT corpus, MAX(position), COUNT(*) FROM proposal_ledger GROUP BY corpus"
                )
            }
        for corpus in sorted(set(journal) | set(ledger)):
            head, count, governance = journal.get(corpus, (-1, 0, 0))
            sha = None
            if head >= 0:
                (sha,) = conn.execute(
                    "SELECT payload_sha256 FROM journal WHERE corpus = ? AND position = ?",
                    (corpus, head),
                ).fetchone()
            p_head, p_count = ledger.get(corpus, (-1, 0))
            p_sha = None
            if p_head >= 0:
                (p_sha,) = conn.execute(
                    "SELECT payload_sha256 FROM proposal_ledger WHERE corpus = ? AND position = ?",
                    (corpus, p_head),
                ).fetchone()
            out[corpus] = {
                "journal_head": head,
                "head_payload_sha256": sha,
                "rows": count,
                "governance_rows": governance,
                "proposal_head": p_head,
                "proposal_head_payload_sha256": p_sha,
                "proposal_rows": p_count,
            }
        return out
    finally:
        conn.close()


_PROPOSAL_SUMMARY_KEYS = ("proposal_head", "proposal_head_payload_sha256", "proposal_rows")


def _summary_matches(
    actual: dict[str, dict[str, Any]], recorded: dict[str, dict[str, Any]]
) -> bool:
    """Compare a restored journal's summary with the manifest's.

    A manifest written before the proposal ledger existed has no proposal
    fields; it matches only if the restored file holds no ledger rows (so no
    unverified ledger row is ever restored).
    """
    if any("proposal_head" in entry for entry in recorded.values()):
        return actual == recorded
    if any(v["proposal_rows"] for v in actual.values()):
        return False
    stripped = {
        c: {k: v for k, v in entry.items() if k not in _PROPOSAL_SUMMARY_KEYS}
        for c, entry in actual.items()
    }
    return stripped == recorded


def _integrity_check(path: Path) -> None:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        (result,) = conn.execute("PRAGMA integrity_check").fetchone()
        (version,) = conn.execute(
            "SELECT value FROM storage_meta WHERE key = 'journal_schema_version'"
        ).fetchone()
        ledger_version = conn.execute(
            "SELECT value FROM storage_meta WHERE key = 'proposal_ledger_schema_version'"
        ).fetchone()
    finally:
        conn.close()
    if result != "ok":
        raise SnapshotError(f"journal copy failed the SQLite integrity check: {result}")
    if version != str(JOURNAL_SCHEMA_VERSION):
        raise SnapshotError(
            f"journal schema version {version!r} is not supported by this code "
            f"({JOURNAL_SCHEMA_VERSION}); restore with the matching code version"
        )
    if ledger_version is not None and ledger_version[0] != str(PROPOSAL_LEDGER_SCHEMA_VERSION):
        raise SnapshotError(
            f"proposal ledger schema version {ledger_version[0]!r} is not supported by "
            f"this code ({PROPOSAL_LEDGER_SCHEMA_VERSION}); restore with the matching code version"
        )


def _tree_digests(root: Path) -> dict[str, str]:
    """sha256 of every regular file under ``root`` (relative POSIX paths).
    Symlinks and special files are refused, never followed."""
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for name in [*dirnames, *filenames]:
            path = base / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise SnapshotError(f"refusing symlink in snapshot projection: {path}")
            if name in filenames:
                if not stat.S_ISREG(mode):
                    raise SnapshotError(f"refusing non-regular file in snapshot: {path}")
                out[path.relative_to(root).as_posix()] = _file_sha256(path)
    return out


def _copy_verified_tree(src: Path, dst: Path, expected: dict[str, str]) -> None:
    """Copy ``src`` to ``dst`` (no symlinks followed), then require the COPY
    to match ``expected`` exactly: same file set, same sha256 per file."""
    if src.is_symlink() or not src.is_dir():
        raise SnapshotError(f"snapshot projection {src} is not a plain directory")
    _tree_digests(src)  # refuses symlinks / special files before copying
    shutil.copytree(src, dst, symlinks=True)
    actual = _tree_digests(dst)
    if actual != expected:
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        changed = sorted(k for k in set(actual) & set(expected) if actual[k] != expected[k])
        raise SnapshotError(
            "snapshot projection does not match its manifest digests "
            f"(missing {len(missing)}, unlisted {len(extra)}, changed {len(changed)})"
        )


def _inside(path: Path, other: Path) -> bool:
    path, other = path.resolve(), other.resolve()
    return path == other or other in path.parents


async def _acquire(lock: ProjectionLock) -> None:
    deadline = lock.deadline()
    delay = 0.002
    while not lock.try_acquire():
        if time.monotonic() > deadline:
            raise lock.timeout_error()
        await asyncio.sleep(delay)
        delay = min(delay * 2, 0.05)


async def snapshot_storage(
    root: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    *,
    include_projection: bool = True,
    lock_timeout_s: float = 120.0,
) -> SnapshotResult:
    """Snapshot the storage root at ``root`` into the NEW directory ``destination``."""
    src = Path(root)
    dest = Path(destination)
    journal = src / JOURNAL_FILENAME
    if not journal.exists():
        raise SnapshotError(f"no journal at {journal}")
    if dest.exists():
        raise SnapshotError(f"snapshot destination {dest} already exists")
    if _inside(dest, src):
        raise SnapshotError("snapshot destination must be outside the storage root")
    if inside_served_output(dest) is not None:
        raise SnapshotError("snapshot destination must not be inside the served output directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.partial-{uuid.uuid4().hex}"
    tmp.mkdir(mode=0o700)
    try:
        projection: dict[str, Any] = {"included": include_projection}
        lock = ProjectionLock(src, timeout_s=lock_timeout_s)
        await _acquire(lock)
        try:
            if include_projection and (src / PROJECTION_DIRNAME).exists():
                handle = await asyncio.to_thread(ProjectionHandle, src)
                try:
                    corpora = await _corpora(journal)
                    states = {c: handle.state(c) for c in corpora}
                    projection["tbox_digest"] = handle.tbox_digest()
                    projection["watermarks"] = {
                        c: {"watermark": s.watermark, "payload_sha256": s.payload_sha256}
                        for c, s in states.items()
                    }
                    await asyncio.to_thread(handle.backup, tmp / PROJECTION_DIRNAME)
                    projection["files"] = await asyncio.to_thread(
                        _tree_digests, tmp / PROJECTION_DIRNAME
                    )
                finally:
                    await asyncio.to_thread(handle.close)
            else:
                projection["included"] = False
            # Journal AFTER the projection: heads >= watermarks in the copy.
            async with aiosqlite.connect(f"file:{journal}?mode=ro", uri=True) as source:
                async with aiosqlite.connect(tmp / JOURNAL_FILENAME) as target:
                    await source.backup(target)
        finally:
            lock.release()

        copied = tmp / JOURNAL_FILENAME
        await asyncio.to_thread(_integrity_check, copied)
        # A self-contained single file: no WAL side files in the snapshot.
        with sqlite3.connect(copied) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
        manifest = {
            "format": SNAPSHOT_FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "code_version": __version__,
            "journal_schema_version": JOURNAL_SCHEMA_VERSION,
            "projection_adapter_version": PROJECTION_ADAPTER_VERSION,
            "journal_sha256": _file_sha256(copied),
            "corpora": await asyncio.to_thread(_journal_summary, copied),
            "projection": projection,
        }
        (tmp / SNAPSHOT_MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        rename_noreplace(tmp, dest)
    except FileExistsError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SnapshotError(f"snapshot destination {dest} appeared during the snapshot") from exc
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return SnapshotResult(path=dest, manifest=manifest)


async def _corpora(journal: Path) -> list[str]:
    """Every corpus in the journal or the proposal ledger, sorted."""
    async with aiosqlite.connect(f"file:{journal}?mode=ro", uri=True) as conn:
        rows = await conn.execute_fetchall("SELECT DISTINCT corpus FROM journal")
        has_ledger = await conn.execute_fetchall(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'proposal_ledger'"
        )
        if has_ledger:
            rows = [*rows, *await conn.execute_fetchall(
                "SELECT DISTINCT corpus FROM proposal_ledger"
            )]
    return sorted({str(r[0]) for r in rows})


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_head_summary(
    entry: dict[str, Any], field: str, head_key: str, digest_key: str, rows_key: str
) -> None:
    head = entry.get(head_key)
    if type(head) is not int or head < -1:
        raise SnapshotError(f"{field}.{head_key} must be an integer of at least -1")

    digest = entry.get(digest_key)
    if head == -1:
        if digest_key not in entry or digest is not None:
            raise SnapshotError(f"{field}.{digest_key} must be null for an empty head")
    elif not _is_sha256(digest):
        raise SnapshotError(f"{field}.{digest_key} must be a lowercase SHA-256 digest")

    rows = entry.get(rows_key)
    if type(rows) is not int or rows != head + 1:
        raise SnapshotError(f"{field}.{rows_key} must be an integer equal to {head_key} + 1")


def _validate_corpus_summaries(corpora: Any, field: str) -> None:
    if not isinstance(corpora, dict):
        raise SnapshotError(f"{field} must be an object")
    has_proposals = any(
        isinstance(entry, dict) and any(key in entry for key in _PROPOSAL_SUMMARY_KEYS)
        for entry in corpora.values()
    )
    for corpus, entry in corpora.items():
        summary = f"{field}[{corpus!r}]"
        if not isinstance(entry, dict):
            raise SnapshotError(f"{summary} must be an object")
        _validate_head_summary(entry, summary, "journal_head", "head_payload_sha256", "rows")
        governance = entry.get("governance_rows")
        if type(governance) is not int or not 0 <= governance <= entry["rows"]:
            raise SnapshotError(f"{summary}.governance_rows must be an integer between 0 and rows")
        if has_proposals:
            _validate_head_summary(entry, summary, *_PROPOSAL_SUMMARY_KEYS)


def _validate_projection(projection: Any, field: str) -> None:
    if not isinstance(projection, dict):
        raise SnapshotError(f"{field} must be an object")
    if not isinstance(projection.get("included"), bool):
        raise SnapshotError(f"{field}.included must be a boolean")
    if "files" not in projection:
        return  # Early v1 manifests can still rebuild their projection from the journal.
    if not projection["included"]:
        raise SnapshotError(f"{field}.files requires {field}.included to be true")
    files = projection["files"]
    if not isinstance(files, dict) or not files:
        raise SnapshotError(f"{field}.files must be a non-empty object of file digests")
    for name, digest in files.items():
        rel = Path(name)
        if not rel.parts or rel.is_absolute() or ".." in rel.parts or "\0" in name:
            raise SnapshotError(f"{field}.files path {name!r} must be a contained relative path")
        if name != rel.as_posix():
            raise SnapshotError(f"{field}.files path {name!r} must be in relative POSIX form")
        if not _is_sha256(digest):
            raise SnapshotError(f"{field}.files[{name!r}] must be a lowercase SHA-256 digest")


def read_snapshot_manifest(snapshot: str | os.PathLike[str]) -> dict[str, Any]:
    """Read the manifest and validate the fields that restore consumes."""
    path = Path(snapshot) / SNAPSHOT_MANIFEST
    try:
        manifest = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"unreadable snapshot manifest {path}: {exc}") from exc
    field = f"snapshot manifest {path}"
    if not isinstance(manifest, dict):
        raise SnapshotError(f"{field} must be a JSON object")
    if manifest.get("format") != SNAPSHOT_FORMAT:
        raise SnapshotError(f"{field} format must be {SNAPSHOT_FORMAT!r}")
    if type(manifest.get("journal_schema_version")) is not int:
        raise SnapshotError(f"{field} journal_schema_version must be an integer")
    if not _is_sha256(manifest.get("journal_sha256")):
        raise SnapshotError(f"{field} journal_sha256 must be a lowercase SHA-256 digest")
    _validate_corpus_summaries(manifest.get("corpora"), f"{field} corpora")
    _validate_projection(manifest.get("projection"), f"{field} projection")
    return manifest


async def restore_storage(
    snapshot: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    *,
    rebuild_projection: bool = True,
    process_pool: bool = False,
) -> RestoreResult:
    """Restore ``snapshot`` into the NEW storage root ``destination``."""
    from folio_insights.storage.context import CorpusStorageContext, StorageConfig

    snap = Path(snapshot)
    dest = Path(destination)
    if dest.exists():
        raise RestoreRefused(
            f"restore destination {dest} already exists; restores go into a new "
            "destination only (never over live or existing data)"
        )
    if _inside(dest, snap) or _inside(snap, dest):
        raise RestoreRefused("restore destination must be separate from the snapshot")
    if inside_served_output(dest) is not None:
        raise RestoreRefused("restore destination must not be inside the served output directory")
    manifest = read_snapshot_manifest(snap)
    if manifest["journal_schema_version"] != JOURNAL_SCHEMA_VERSION:
        raise SnapshotError(
            f"snapshot journal schema {manifest['journal_schema_version']!r} does not "
            f"match this code ({JOURNAL_SCHEMA_VERSION}); restore with the matching code"
        )
    projection = manifest["projection"]
    use_projection = (
        not rebuild_projection and projection["included"] and (snap / PROJECTION_DIRNAME).exists()
    )
    if use_projection and "files" not in projection:
        raise SnapshotError(
            "snapshot manifest lists no projection file digests; restore with "
            "rebuild_projection=True"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.restoring-{uuid.uuid4().hex}"
    tmp.mkdir(mode=0o700)
    try:
        journal = tmp / JOURNAL_FILENAME
        await asyncio.to_thread(shutil.copy2, snap / JOURNAL_FILENAME, journal)
        if _file_sha256(journal) != manifest["journal_sha256"]:
            raise SnapshotError("snapshot journal does not match its manifest digest")
        await asyncio.to_thread(_integrity_check, journal)
        summary = await asyncio.to_thread(_journal_summary, journal)
        if not _summary_matches(summary, manifest["corpora"]):
            raise SnapshotError("snapshot journal heads do not match its manifest")

        if use_projection:
            await asyncio.to_thread(
                _copy_verified_tree, snap / PROJECTION_DIRNAME, tmp / PROJECTION_DIRNAME,
                projection["files"],
            )

        # Open every corpus: replays journal rows past each watermark and
        # rebuilds any projection whose watermark digest does not match.
        config = StorageConfig(event_verifier=None, process_pool=process_pool)
        heads: dict[str, int] = {}
        for corpus, expected in summary.items():
            # Without a copied projection this open IS the rebuild: the empty
            # projection replays the whole journal (bulk path when large).
            ctx = await CorpusStorageContext.open(tmp, corpus, config=config)
            try:
                status = await ctx.status()
                proposal_head = await ctx.proposals.head()
            finally:
                await ctx.close()
            if not status.journal_head == status.projection_watermark == expected[
                "journal_head"
            ]:
                raise SnapshotError(
                    f"restored corpus {corpus!r} did not reach journal head "
                    f"{expected['journal_head']}"
                )
            if proposal_head != expected["proposal_head"]:
                raise SnapshotError(
                    f"restored corpus {corpus!r} proposal ledger is at {proposal_head}, "
                    f"not the recorded head {expected['proposal_head']}"
                )
            heads[corpus] = status.journal_head
        rename_noreplace(tmp, dest)
    except FileExistsError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RestoreRefused(f"restore destination {dest} appeared during the restore") from exc
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return RestoreResult(
        path=dest, corpora=heads, projection="restored" if use_projection else "rebuilt"
    )


__all__ = [
    "SNAPSHOT_FORMAT",
    "SNAPSHOT_MANIFEST",
    "RestoreRefused",
    "RestoreResult",
    "SnapshotError",
    "SnapshotResult",
    "read_snapshot_manifest",
    "restore_storage",
    "snapshot_storage",
]
