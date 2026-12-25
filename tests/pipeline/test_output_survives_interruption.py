"""An interrupted write leaves the previous output file whole, never a truncated one."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from folio_insights.config import Settings
from folio_insights.models.corpus import CorpusManifest
from folio_insights.models.task import DiscoveryJob
from folio_insights.pipeline.discovery.orchestrator import TaskDiscoveryOrchestrator
from folio_insights.quality.output_formatter import OutputFormatter
from folio_insights.services.corpus_registry import CorpusRegistry


@pytest.fixture()
def die_mid_write(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Return a function that makes the nth ``json.dump`` stop after a few bytes."""
    real = json.dump

    def arm(nth: int) -> None:
        calls = iter(range(1, 100))

        def dump(data, handle, **kw):  # noqa: ANN001, ANN003, ANN202
            if next(calls) == nth:
                handle.write('{"trunc')
                raise KeyboardInterrupt  # as a stopped process: not an Exception
            return real(data, handle, **kw)

        monkeypatch.setattr(json, "dump", dump)

    return arm


def _only(directory: Path, expected: dict[str, object]) -> None:
    found = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in directory.iterdir()}
    assert found == expected  # the old content, and no temporary file left behind


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_extraction_files(tmp_path: Path, die_mid_write, nth: int) -> None:  # noqa: ANN001
    write = OutputFormatter().write_output
    names = ["extraction.json", "review.json", "proposed_classes.json"]
    write(tmp_path, "c", *[{"run": 1}] * 3)
    die_mid_write(nth)
    with pytest.raises(KeyboardInterrupt):
        write(tmp_path, "c", *[{"run": 2}] * 3)
    _only(tmp_path / "c", {n: {"run": 2 if i < nth else 1} for i, n in enumerate(names, 1)})


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_discovery_files(tmp_path: Path, die_mid_write, nth: int) -> None:  # noqa: ANN001
    orchestrator = TaskDiscoveryOrchestrator(Settings(_env_file=None), stages=[])
    job = DiscoveryJob(corpus_name="c", source_dir=tmp_path)
    corpus = tmp_path / "c"
    orchestrator._write_output(job, corpus, [])
    before = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in corpus.iterdir()}
    assert len(before) == 3
    die_mid_write(nth)
    with pytest.raises(KeyboardInterrupt):
        orchestrator._write_output(job, corpus, [])
    _only(corpus, before)


def test_corpus_manifest(tmp_path: Path, die_mid_write) -> None:  # noqa: ANN001
    path = CorpusRegistry("c").save(tmp_path)
    before = json.loads(path.read_text(encoding="utf-8"))
    die_mid_write(1)
    with pytest.raises(KeyboardInterrupt):
        CorpusRegistry("c").save(tmp_path)
    _only(tmp_path, {path.name: before})


@pytest.mark.parametrize("content", ['{"name": "c", "docu', "[]", '{"documents": 3}'])
def test_unreadable_manifest_starts_fresh_instead_of_failing_every_run(
    tmp_path: Path, content: str
) -> None:
    (tmp_path / "corpus-c.json").write_text(content, encoding="utf-8")
    registry = CorpusRegistry.load(tmp_path, "c")
    assert registry.manifest.documents == [] and registry.manifest.name == "c"


def test_replaced_file_keeps_ordinary_permissions(tmp_path: Path) -> None:
    ordinary = tmp_path / "ordinary"
    ordinary.touch()
    path = CorpusRegistry("c").save(tmp_path / "c")
    assert path.stat().st_mode == ordinary.stat().st_mode  # readable by the API's user too
    assert CorpusManifest(**json.loads(path.read_text(encoding="utf-8"))).name == "c"
