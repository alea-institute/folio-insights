"""Snapshot manifest validation without opening a journal or projection."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from folio_insights.storage.backup import (
    SNAPSHOT_FORMAT,
    SNAPSHOT_MANIFEST,
    SnapshotError,
    read_snapshot_manifest,
    restore_storage,
)
from folio_insights.storage.journal import JOURNAL_FILENAME, JOURNAL_SCHEMA_VERSION
from folio_insights.storage.projection import PROJECTION_DIRNAME

_SHA = "a" * 64
_MISSING = object()


@pytest.fixture
def manifest() -> dict[str, Any]:
    return {
        "format": SNAPSHOT_FORMAT,
        "journal_schema_version": JOURNAL_SCHEMA_VERSION,
        "journal_sha256": _SHA,
        "corpora": {
            "c": {
                "journal_head": 0,
                "head_payload_sha256": _SHA,
                "rows": 1,
                "governance_rows": 0,
                "proposal_head": -1,
                "proposal_head_payload_sha256": None,
                "proposal_rows": 0,
            }
        },
        "projection": {"included": True, "files": {"data/000001.sst": _SHA}},
    }


def _write_manifest(snapshot: Path, manifest: Any) -> None:
    (snapshot / SNAPSHOT_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")


async def _assert_refused_before_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: Any,
    message: str,
    *,
    rebuild_projection: bool = True,
) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    _write_manifest(snapshot, manifest)
    (snapshot / JOURNAL_FILENAME).write_bytes(b"placeholder journal")
    projection = snapshot / PROJECTION_DIRNAME
    projection.mkdir()
    (projection / "CURRENT").write_bytes(b"placeholder projection")
    before = {p.relative_to(snapshot): p.read_bytes() for p in snapshot.rglob("*") if p.is_file()}

    parent = tmp_path / "new-parent"
    destination = parent / "restored"
    mkdir = Path.mkdir

    def guard_mkdir(path: Path, *args: Any, **kwargs: Any) -> None:
        assert path != parent and parent not in path.parents, f"restore tried to create {path}"
        mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", guard_mkdir)
    with pytest.raises(SnapshotError, match=message):
        await restore_storage(snapshot, destination, rebuild_projection=rebuild_projection)

    assert not parent.exists()
    assert {p.relative_to(snapshot): p.read_bytes() for p in snapshot.rglob("*") if p.is_file()} == before
    assert set(tmp_path.iterdir()) == {snapshot}


@pytest.mark.asyncio
@pytest.mark.parametrize("root", [None, [], True, 1, "manifest"])
async def test_restore_rejects_non_object_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Any
) -> None:
    await _assert_refused_before_writes(tmp_path, monkeypatch, root, "JSON object")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("format", _MISSING, "format"),
        ("format", "folio-insights/storage-snapshot/v2", "format"),
        ("format", [], "format"),
        ("journal_schema_version", _MISSING, "journal_schema_version"),
        ("journal_schema_version", True, "journal_schema_version"),
        ("journal_schema_version", 1.0, "journal_schema_version"),
        ("journal_schema_version", "1", "journal_schema_version"),
        ("journal_schema_version", JOURNAL_SCHEMA_VERSION + 1, "journal schema"),
        ("journal_sha256", _MISSING, "journal_sha256"),
        ("journal_sha256", 42, "journal_sha256"),
        ("journal_sha256", "g" * 64, "journal_sha256"),
        ("journal_sha256", "abc", "journal_sha256"),
        ("corpora", _MISSING, "corpora"),
        ("corpora", [], "corpora"),
        ("corpora.c", [], "corpora"),
        ("corpora.c.journal_head", _MISSING, "journal_head"),
        ("corpora.c.journal_head", True, "journal_head"),
        ("corpora.c.journal_head", -2, "journal_head"),
        ("corpora.c.head_payload_sha256", _MISSING, "head_payload_sha256"),
        ("corpora.c.head_payload_sha256", None, "head_payload_sha256"),
        ("corpora.c.rows", _MISSING, "rows"),
        ("corpora.c.rows", 1.0, "rows"),
        ("corpora.c.rows", 2, "rows"),
        ("corpora.c.governance_rows", _MISSING, "governance_rows"),
        ("corpora.c.governance_rows", 2, "governance_rows"),
        ("corpora.c.proposal_head", _MISSING, "proposal_head"),
        ("corpora.c.proposal_head", "0", "proposal_head"),
        ("corpora.c.proposal_head_payload_sha256", _MISSING, "proposal_head_payload_sha256"),
        ("corpora.c.proposal_head_payload_sha256", _SHA, "proposal_head_payload_sha256"),
        ("corpora.c.proposal_rows", -1, "proposal_rows"),
        ("corpora.legacy", {
            "journal_head": 0, "head_payload_sha256": _SHA, "rows": 1, "governance_rows": 0,
        }, "proposal_head"),
        ("projection", _MISSING, "projection"),
        ("projection", [], "projection"),
        ("projection.included", _MISSING, "projection.included"),
        ("projection.included", 1, "projection.included"),
        ("projection.included", False, "projection.files"),
        ("projection.files", None, "projection.files"),
        ("projection.files", [], "projection.files"),
        ("projection.files", {}, "projection.files"),
        ("projection.files", {"CURRENT": None}, "projection.files"),
        ("projection.files", {"CURRENT": "not-a-digest"}, "projection.files"),
        ("projection.files", {"../CURRENT": _SHA}, "projection.files"),
        ("projection.files", {"/CURRENT": _SHA}, "projection.files"),
        ("projection.files", {"": _SHA}, "projection.files"),
    ],
)
async def test_restore_rejects_malformed_manifest_field(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: dict[str, Any],
    field: str,
    value: Any,
    message: str,
) -> None:
    *parents, key = field.split(".")
    record = manifest
    for part in parents:
        record = record[part]
    if value is _MISSING:
        del record[key]
    else:
        record[key] = value

    await _assert_refused_before_writes(tmp_path, monkeypatch, manifest, re.escape(message))


@pytest.mark.asyncio
async def test_copy_refuses_legacy_projection_without_file_digests_before_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: dict[str, Any]
) -> None:
    del manifest["projection"]["files"]
    for key in ("proposal_head", "proposal_head_payload_sha256", "proposal_rows"):
        del manifest["corpora"]["c"][key]
    await _assert_refused_before_writes(
        tmp_path, monkeypatch, manifest, "rebuild_projection=True", rebuild_projection=False
    )


@pytest.mark.parametrize(
    "shape",
    ["current", "journal-only", "ledger-only", "legacy", "legacy-no-file-digests", "empty"],
)
def test_read_accepts_snapshot_manifest_shapes(
    tmp_path: Path, manifest: dict[str, Any], shape: str
) -> None:
    if shape in {"journal-only", "empty"}:
        manifest["projection"] = {"included": False}
    if shape == "empty":
        manifest["corpora"] = {}
    if shape == "ledger-only":
        manifest["corpora"]["c"].update(
            journal_head=-1,
            head_payload_sha256=None,
            rows=0,
            proposal_head=0,
            proposal_head_payload_sha256=_SHA,
            proposal_rows=1,
        )
    if shape in {"legacy", "legacy-no-file-digests"}:
        for key in ("proposal_head", "proposal_head_payload_sha256", "proposal_rows"):
            del manifest["corpora"]["c"][key]
    if shape == "legacy-no-file-digests":
        del manifest["projection"]["files"]
    _write_manifest(tmp_path, manifest)

    assert read_snapshot_manifest(tmp_path) == manifest
