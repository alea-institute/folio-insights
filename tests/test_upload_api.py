"""Integration tests for file upload API with ZIP extraction and safety checks."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from api import main as api_main
from api.main import app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def configure_tmp_output(tmp_path: Path):
    """Point the API at a temporary directory for each test."""
    api_main.configure(output_dir=tmp_path)
    yield tmp_path


@pytest.fixture()
async def client():
    """Async HTTPX test client."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _create_corpus(client: AsyncClient, name: str = "Test Corpus") -> str:
    """Helper to create a corpus and return its id."""
    resp = await client.post("/api/v1/corpora", json={"name": name})
    assert resp.status_code == 201
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_upload_single_md_file(client: AsyncClient, configure_tmp_output: Path):
    """Upload a single .md file and verify it lands in sources/."""
    corpus_id = await _create_corpus(client)

    content = b"# Hello World\n\nThis is a test document."
    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[("files", ("test.md", content, "text/markdown"))],
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 1
    assert data["uploaded"][0]["filename"] == "test.md"

    # Verify file on disk
    source_file = configure_tmp_output / corpus_id / "sources" / "test.md"
    assert source_file.exists()
    assert source_file.read_bytes() == content


async def test_upload_multiple_files(client: AsyncClient, configure_tmp_output: Path):
    """Upload multiple files in a single request."""
    corpus_id = await _create_corpus(client)

    files = [
        ("files", ("doc1.md", b"# Doc 1", "text/markdown")),
        ("files", ("doc2.txt", b"Plain text content", "text/plain")),
        ("files", ("doc3.csv", b"a,b,c\n1,2,3", "text/csv")),
    ]

    resp = await client.post(f"/api/v1/corpus/{corpus_id}/upload", files=files)
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 3

    # Verify all files on disk
    sources = configure_tmp_output / corpus_id / "sources"
    assert (sources / "doc1.md").exists()
    assert (sources / "doc2.txt").exists()
    assert (sources / "doc3.csv").exists()


async def test_upload_unsupported_format(client: AsyncClient):
    """Upload a file with unsupported extension returns 400."""
    corpus_id = await _create_corpus(client)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[("files", ("malware.exe", b"MZ...", "application/octet-stream"))],
    )

    assert resp.status_code == 400
    assert "malware.exe" in resp.json()["detail"]


async def test_upload_to_nonexistent_corpus(client: AsyncClient):
    """Upload to a nonexistent corpus returns 404."""
    resp = await client.post(
        "/api/v1/corpus/does-not-exist/upload",
        files=[("files", ("test.md", b"# Test", "text/markdown"))],
    )
    assert resp.status_code == 404


async def test_upload_zip_extraction(client: AsyncClient, configure_tmp_output: Path):
    """Upload a ZIP archive and verify its contents are extracted."""
    corpus_id = await _create_corpus(client)

    # Create an in-memory ZIP with 2 markdown files
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("chapter1.md", "# Chapter 1\n\nIntroduction.")
        zf.writestr("chapter2.md", "# Chapter 2\n\nBody text.")
    buf.seek(0)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[("files", ("archive.zip", buf.getvalue(), "application/zip"))],
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 2

    # Verify extracted files on disk
    sources = configure_tmp_output / corpus_id / "sources"
    assert (sources / "chapter1.md").exists()
    assert (sources / "chapter2.md").exists()
    assert (sources / "chapter1.md").read_text() == "# Chapter 1\n\nIntroduction."


async def test_zip_path_traversal_protection(client: AsyncClient, configure_tmp_output: Path):
    """ZIP with path traversal entries returns 400 and writes nothing outside corpus."""
    corpus_id = await _create_corpus(client)

    # Create a malicious ZIP with a path traversal entry
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "I should not exist outside corpus dir")
    buf.seek(0)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[("files", ("evil.zip", buf.getvalue(), "application/zip"))],
    )

    assert resp.status_code == 400
    assert "escapes target directory" in resp.json()["detail"]

    # Verify evil file was NOT written outside corpus directory
    evil_path = configure_tmp_output / corpus_id / "evil.txt"
    assert not evil_path.exists()

    # Also check parent directory
    evil_parent = configure_tmp_output / "evil.txt"
    assert not evil_parent.exists()


async def test_list_files_after_upload(client: AsyncClient):
    """Files uploaded are visible in the corpus file listing."""
    corpus_id = await _create_corpus(client)

    await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[
            ("files", ("notes.md", b"# Notes", "text/markdown")),
            ("files", ("data.csv", b"col1,col2\n1,2", "text/csv")),
        ],
    )

    resp = await client.get(f"/api/v1/corpora/{corpus_id}/files")
    assert resp.status_code == 200
    files = resp.json()
    filenames = [f["filename"] for f in files]
    assert "notes.md" in filenames
    assert "data.csv" in filenames


async def test_upload_all_supported_formats(client: AsyncClient):
    """Verify all 14 supported formats are accepted (no 400 error)."""
    corpus_id = await _create_corpus(client)

    extensions = [
        ".md", ".txt", ".docx", ".pdf", ".html", ".htm", ".rtf",
        ".eml", ".msg", ".xml", ".csv", ".xlsx", ".tsv", ".wpd",
    ]

    files_to_upload = [
        ("files", (f"test{ext}", b"content", "application/octet-stream"))
        for ext in extensions
    ]

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=files_to_upload,
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == len(extensions)


def test_the_viewer_and_ingestion_know_the_same_formats() -> None:
    """The viewer sends what upload accepts, and ingestion reads all of it."""
    from api.routes.upload import _ALL_ACCEPTED, SUPPORTED_EXTENSIONS
    from folio_insights.pipeline.stages import ingestion

    viewer = Path(__file__).parents[1] / "viewer/src/lib/sources.ts"
    [sent] = re.findall(r"'([.\w,]+)'\.split", viewer.read_text(encoding="utf-8"))
    assert set(sent.split(",")) == _ALL_ACCEPTED
    assert ingestion.SUPPORTED_EXTENSIONS - SUPPORTED_EXTENSIONS == {".doc"}
    assert SUPPORTED_EXTENSIONS <= ingestion.SUPPORTED_EXTENSIONS


async def test_zip_skips_macosx_entries(client: AsyncClient, configure_tmp_output: Path):
    """ZIP extraction skips __MACOSX metadata entries."""
    corpus_id = await _create_corpus(client)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("real_file.md", "# Real content")
        zf.writestr("__MACOSX/._real_file.md", "macOS resource fork")
    buf.seek(0)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/upload",
        files=[("files", ("mac_archive.zip", buf.getvalue(), "application/zip"))],
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 1
    assert data["uploaded"][0]["filename"] == "real_file.md"

    # __MACOSX directory should not be created
    sources = configure_tmp_output / corpus_id / "sources"
    assert not (sources / "__MACOSX").exists()


async def test_zip_rejects_sibling_prefix_escape(client: AsyncClient, configure_tmp_output: Path):
    corpus_id = await _create_corpus(client)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('../sources-escape/evil.txt', 'synthetic escape')
    resp = await client.post(
        f'/api/v1/corpus/{corpus_id}/upload',
        files=[('files', ('escape.zip', buf.getvalue(), 'application/zip'))],
    )
    assert resp.status_code == 400
    assert not (configure_tmp_output / corpus_id / 'sources-escape' / 'evil.txt').exists()


@pytest.mark.parametrize('filename', ['../escaped.txt', 'nested/escaped.txt', r'..\escaped.txt'])
async def test_upload_rejects_path_filenames(client: AsyncClient, configure_tmp_output: Path, filename: str):
    corpus_id = await _create_corpus(client)
    resp = await client.post(
        f'/api/v1/corpus/{corpus_id}/upload',
        files=[('files', (filename, b'synthetic escape', 'text/plain'))],
    )
    assert resp.status_code == 400
    assert not (configure_tmp_output / corpus_id / 'escaped.txt').exists()


async def test_upload_rejects_symlink_destination(client: AsyncClient, configure_tmp_output: Path):
    corpus_id = await _create_corpus(client)
    outside = configure_tmp_output / 'outside.txt'
    outside.write_text('original')
    sources = configure_tmp_output / corpus_id / 'sources'
    sources.mkdir(exist_ok=True)
    (sources / 'link.txt').symlink_to(outside)
    resp = await client.post(
        f'/api/v1/corpus/{corpus_id}/upload',
        files=[('files', ('link.txt', b'overwrite', 'text/plain'))],
    )
    assert resp.status_code == 400
    assert outside.read_text() == 'original'


# ---------------------------------------------------------------------------
# A rejected or interrupted upload leaves the corpus's sources as they were
# ---------------------------------------------------------------------------


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _sources(root: Path, corpus_id: str) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (root / corpus_id / "sources").iterdir()}


async def _upload(client: AsyncClient, corpus_id: str, *files: tuple[str, bytes]):
    return await client.post(f"/api/v1/corpus/{corpus_id}/upload", files=[
        ("files", (name, data, "application/octet-stream")) for name, data in files])


@pytest.mark.parametrize("case", ["escape", "corrupt-entry", "not-a-zip"])
async def test_rejected_zip_changes_no_source(
    client: AsyncClient, configure_tmp_output: Path, case: str
):
    corpus_id = await _create_corpus(client)
    await _upload(client, corpus_id, ("a.md", b"original"))
    archive = {
        "escape": _zip({"a.md": b"replaced", "../../evil.md": b"x"}),
        "corrupt-entry": _zip({"a.md": b"replaced", "b.md": b"PAYLOAD"}).replace(
            b"PAYLOAD", b"DAMAGED", 1),
        "not-a-zip": b"plain text",
    }[case]

    resp = await _upload(client, corpus_id, ("bundle.zip", archive))

    assert resp.status_code == 400
    assert _sources(configure_tmp_output, corpus_id) == {"a.md": b"original"}


async def test_bad_filename_rejects_the_whole_request(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _create_corpus(client)
    resp = await _upload(client, corpus_id, ("good.md", b"x"), ("..\\bad.md", b"x"))
    assert resp.status_code == 400
    assert _sources(configure_tmp_output, corpus_id) == {}


@pytest.mark.parametrize("name", ["a.md", "bundle.zip"])
async def test_interrupted_upload_keeps_the_previous_source(
    client: AsyncClient, configure_tmp_output: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    corpus_id = await _create_corpus(client)
    await _upload(client, corpus_id, ("a.md", b"original"))
    from api.routes import upload

    real = upload.shutil.copyfileobj

    def full_disk(src, dst, *args):
        if "sources" in str(dst.name):
            dst.write(b"orig")
            raise OSError("disk full")
        return real(src, dst, *args)

    monkeypatch.setattr(upload.shutil, "copyfileobj", full_disk)
    data = _zip({"a.md": b"replaced"}) if name.endswith(".zip") else b"replaced"
    with pytest.raises(OSError):
        await _upload(client, corpus_id, (name, data))
    assert _sources(configure_tmp_output, corpus_id) == {"a.md": b"original"}


def _tree(root: Path, corpus_id: str) -> dict[str, bytes]:
    sources = root / corpus_id / "sources"
    return {str(p.relative_to(sources)): p.read_bytes() for p in sources.rglob("*") if p.is_file()}


def _damaged(compression: int) -> bytes:
    """An archive whose directory is fine but whose one compressed entry is not."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        zf.writestr("b.md", bytes(range(256)) * 40)
        info = zf.infolist()[0]
    raw = bytearray(buf.getvalue())
    start = 30 + len(info.filename)
    for i in range(start + 9, start + info.compress_size):
        raw[i] ^= 0xFF
    return bytes(raw)


@pytest.mark.parametrize("bad", ["escape", "corrupt-entry", "not-a-zip"])
@pytest.mark.parametrize("first", ["a.md", "good.zip"])
async def test_bad_archive_rejects_the_files_before_it(
    client: AsyncClient, configure_tmp_output: Path, first: str, bad: str
):
    corpus_id = await _create_corpus(client)
    await _upload(client, corpus_id, ("a.md", b"original"))
    good = b"replaced" if first == "a.md" else _zip({"a.md": b"replaced"})
    archive = {
        "escape": _zip({"../../evil.md": b"x"}),
        "corrupt-entry": _zip({"b.md": b"PAYLOAD"}).replace(b"PAYLOAD", b"DAMAGED", 1),
        "not-a-zip": b"plain text",
    }[bad]

    resp = await _upload(client, corpus_id, (first, good), ("bad.zip", archive))

    assert resp.status_code == 400
    assert _tree(configure_tmp_output, corpus_id) == {"a.md": b"original"}


@pytest.mark.parametrize("compression", [
    zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
async def test_damaged_compressed_entry_is_a_bad_request(
    client: AsyncClient, configure_tmp_output: Path, compression: int
):
    corpus_id = await _create_corpus(client)
    resp = await _upload(client, corpus_id, ("bad.zip", _damaged(compression)))
    assert resp.status_code == 400
    assert _tree(configure_tmp_output, corpus_id) == {}


@pytest.mark.parametrize("entries", [
    {"a.md": b"new", "d": b"a folder is here"},
    {"a.md": b"new", "a.md/x.md": b"a file is here"},
    {"a.md": b"new", "p.md": b"file", "p.md/x.md": b"and folder"},
    {"a.md": b"new", "p.md/x.md": b"folder", "p.md": b"and file"},
    {"a.md": b"new", "n" * 300 + ".md": b"name too long"},
], ids=["over-folder", "under-file", "file-then-folder", "folder-then-file", "long-name"])
async def test_entry_that_cannot_be_stored_changes_no_source(
    client: AsyncClient, configure_tmp_output: Path, entries: dict[str, bytes]
):
    corpus_id = await _create_corpus(client)
    await _upload(client, corpus_id, ("a.md", b"original"), ("s.zip", _zip({"d/i.md": b"i"})))
    before = _tree(configure_tmp_output, corpus_id)

    resp = await _upload(client, corpus_id, ("bad.zip", _zip(entries)))

    assert resp.status_code == 400 and "Cannot store a file at" in resp.json()["detail"]
    assert _tree(configure_tmp_output, corpus_id) == before


async def test_longest_file_name_still_uploads(client: AsyncClient, configure_tmp_output: Path):
    corpus_id = await _create_corpus(client)
    name = "a" * 252 + ".md"  # 255 bytes, the usual file-system limit
    resp = await _upload(client, corpus_id, (name, b"x"), ("b.zip", _zip({f"d/{name}": b"y"})))
    assert resp.status_code == 200
    assert _tree(configure_tmp_output, corpus_id) == {name: b"x", f"d/{name}": b"y"}


async def test_last_file_of_a_repeated_name_wins(client: AsyncClient, configure_tmp_output: Path):
    corpus_id = await _create_corpus(client)
    resp = await _upload(
        client, corpus_id, ("a.md", b"1"), ("b.zip", _zip({"a.md": b"2"})), ("a.md", b"3"))
    assert resp.status_code == 200 and resp.json()["count"] == 3
    assert _tree(configure_tmp_output, corpus_id) == {"a.md": b"3"}


async def test_zip_skips_and_names_what_extraction_cannot_read(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _create_corpus(client)
    archive = _zip({name: b"x" for name in (
        "notes.md", "a/page.htm", "a/photo.JPG", "inner.zip", "LICENSE", ".DS_Store", "a/Thumbs.db")})
    resp = await client.post(f"/api/v1/corpus/{corpus_id}/upload",
                             files=[("files", ("m.zip", archive, "application/zip"))])
    assert resp.status_code == 200
    assert [f["filename"] for f in resp.json()["uploaded"]] == ["notes.md", "page.htm"]
    assert resp.json()["skipped"] == ["photo.JPG", "inner.zip", "LICENSE"]
    files = (await client.get(f"/api/v1/corpora/{corpus_id}/files")).json()
    assert sorted(f["filename"] for f in files) == ["a/page.htm", "notes.md"]


async def test_zip_leaves_out_clutter_with_a_readable_extension(
    client: AsyncClient, configure_tmp_output: Path
):
    """The file list hides a dot file, so its units would come from a source nobody can see."""
    corpus_id = await _create_corpus(client)
    archive = _zip({name: b"x" for name in ("notes.md", ".notes.md", "a/._notes.md", "a/~$brief.docx")})
    resp = await client.post(f"/api/v1/corpus/{corpus_id}/upload",
                             files=[("files", ("m.zip", archive, "application/zip"))])
    assert resp.status_code == 200
    assert [f["filename"] for f in resp.json()["uploaded"]] == ["notes.md"]
    assert resp.json()["skipped"] == []
    assert _tree(configure_tmp_output, corpus_id) == {"notes.md": b"x"}
