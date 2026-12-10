"""Record boundaries in the synchronous bridge provenance manifest."""

from pathlib import Path

import pytest

from folio_insights.bridge_ingest.manifest import (
    append_manifest,
    manifest_lines,
    manifest_path,
    read_manifest,
)
from folio_insights.bridge_ingest.mapping import ManifestEntry, ManifestSource

CORPUS = "synthetic"


def _entry(name: str) -> ManifestEntry:
    return ManifestEntry(
        iri=f"urn:bridge:{name}",
        source_uri="urn:document:synthetic",
        sources=[
            ManifestSource(
                document_id="synthetic-document",
                proposition_id=name,
                proposition_type="synthetic",
                disposition="kept",
            )
        ],
    )


@pytest.mark.parametrize(
    "tail",
    [b'{"iri":', b'{"iri":"torn-\xc3'],
    ids=["incomplete-json", "incomplete-utf8"],
)
def test_append_after_torn_record(tmp_path: Path, tail: bytes) -> None:
    earlier, later = _entry("earlier"), _entry("later")
    assert append_manifest(tmp_path, CORPUS, [earlier]) == (1, [])
    path = manifest_path(tmp_path)
    with path.open("ab") as fh:
        fh.write(tail)

    earlier_rows = {earlier.iri: manifest_lines(CORPUS, [earlier])}
    assert read_manifest(tmp_path, CORPUS) == earlier_rows

    assert append_manifest(tmp_path, CORPUS, [later]) == (1, [])
    expected = {**earlier_rows, later.iri: manifest_lines(CORPUS, [later])}
    assert read_manifest(tmp_path, CORPUS) == expected

    repaired = path.read_bytes()
    assert append_manifest(tmp_path, CORPUS, [later]) == (0, [])
    assert path.read_bytes() == repaired
    assert read_manifest(tmp_path, CORPUS) == expected


def test_append_after_valid_record_without_newline(tmp_path: Path) -> None:
    earlier, later = _entry("earlier"), _entry("later")
    assert append_manifest(tmp_path, CORPUS, [earlier]) == (1, [])
    path = manifest_path(tmp_path)
    path.write_bytes(path.read_bytes().removesuffix(b"\n"))

    earlier_rows = {earlier.iri: manifest_lines(CORPUS, [earlier])}
    assert read_manifest(tmp_path, CORPUS) == earlier_rows

    assert append_manifest(tmp_path, CORPUS, [earlier, later]) == (1, [])
    expected = {**earlier_rows, later.iri: manifest_lines(CORPUS, [later])}
    assert read_manifest(tmp_path, CORPUS) == expected

    repaired = path.read_bytes()
    assert append_manifest(tmp_path, CORPUS, [earlier, later]) == (0, [])
    assert path.read_bytes() == repaired
    assert read_manifest(tmp_path, CORPUS) == expected
