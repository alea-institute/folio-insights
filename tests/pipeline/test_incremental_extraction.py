"""A second extraction run keeps the units of unchanged sources.

Ingestion, checkpoints, the manifest and output writing are real; ``_Units`` stands in for the
stages between them (one unit per ingested source, with a random ID as in production).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from folio_insights.config import Settings
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span
from folio_insights.pipeline.orchestrator import PipelineCheckpoint, PipelineOrchestrator
from folio_insights.pipeline.stages.base import InsightsJob, InsightsPipelineStage
from folio_insights.pipeline.stages.deduplicator import DeduplicatorStage
from folio_insights.pipeline.stages.ingestion import IngestionStage


class _Units(InsightsPipelineStage):
    name = "units"

    def __init__(self) -> None:
        self.saw: list[list[str]] = []
        self.crash = False
        self.metadata: dict = {}

    async def execute(self, job: InsightsJob) -> InsightsJob:
        if self.crash:
            raise RuntimeError("crash")
        assert job.units == []  # carried units never reach the per-unit stages
        self.saw.append(sorted(Path(k).name for k in job.metadata.get("ingested", {})))
        job.units = [
            KnowledgeUnit(text=data["text"], original_span=Span(start=0, end=1, source_file=key),
                          unit_type=KnowledgeType.ADVICE, source_file=key, confidence=0.9,
                          content_hash=data["text"])
            for key, data in job.metadata.get("ingested", {}).items()
        ]
        job.metadata.update(json.loads(json.dumps(self.metadata)))
        return job


class Corpus:
    def __init__(self, tmp: Path) -> None:
        self.out = tmp / "out"
        self.src = tmp / "src"
        self.src.mkdir()
        self.tmp = tmp
        self.units = _Units()
        self.jobs = 0
        self.settings = Settings(_env_file=None, output_dir=self.out, corpus_name="c")

    def write(self, name: str, text: str) -> None:
        (self.src / f"{name}.xml").write_text(f"<r>{text}</r>", encoding="utf-8")

    async def process(self, *, resume: bool = True, queued: bool = True) -> InsightsJob:
        """One run: ``queued`` uses a job-scoped checkpoint directory, as the API worker does."""
        self.jobs += 1
        stages = [IngestionStage(self.settings), self.units, DeduplicatorStage()]
        return await PipelineOrchestrator(self.settings, stages=stages).run(
            self.src, "c", resume=resume,
            checkpoint_dir=self.tmp / f"job-{self.jobs}" if queued else None,
        )

    @property
    def extraction(self) -> Path:
        return self.out / "c" / "extraction.json"

    def ids(self) -> dict[str, str]:
        return {u["text"]: u["id"] for u in self.output()["units"]}

    def output(self) -> dict:
        return json.loads(self.extraction.read_text(encoding="utf-8"))

    def documents(self) -> list[str]:
        manifest = json.loads((self.out / "c" / "corpus-c.json").read_text(encoding="utf-8"))
        return sorted(Path(d["file_path"]).name for d in manifest["documents"])


@pytest.fixture()
def corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Corpus:
    # Near-duplicate removal needs the embedding model; exact deduplication stays real.
    monkeypatch.setattr(DeduplicatorStage, "_near_dedup", lambda self, units: (units, 0))
    return Corpus(tmp_path)


async def test_adding_a_source_keeps_the_others_and_their_ids(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    await corpus.process()
    before = corpus.ids()
    corpus.write("b", "beta")

    job = await corpus.process()

    assert set(corpus.ids()) == {"alpha", "beta"}
    assert corpus.ids()["alpha"] == before["alpha"]  # review decisions key on the unit ID
    assert corpus.units.saw == [["a.xml"], ["b.xml"]]  # "a" was not extracted (or paid for) again
    assert corpus.documents() == ["a.xml", "b.xml"]
    assert len(job.units) == len(job.documents) == 2
    assert corpus.output()["summary"]["documents_processed"] == 2


async def test_unchanged_sources_leave_the_output_alone(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    corpus.write("b", "beta")
    await corpus.process()
    stamp, raw = corpus.extraction.stat().st_mtime_ns, corpus.extraction.read_bytes()

    job = await corpus.process()

    assert (corpus.extraction.stat().st_mtime_ns, corpus.extraction.read_bytes()) == (stamp, raw)
    assert len(job.units) == 2 and len(job.documents) == 2
    assert len(corpus.units.saw) == 1


async def test_changed_and_removed_sources_do_not_carry(corpus: Corpus) -> None:
    for name, text in (("a", "alpha"), ("b", "beta"), ("c", "gamma")):
        corpus.write(name, text)
    await corpus.process()
    kept = corpus.ids()["gamma"]
    corpus.write("a", "alpha two")
    (corpus.src / "b.xml").unlink()

    await corpus.process()

    assert set(corpus.ids()) == {"alpha two", "gamma"} and corpus.ids()["gamma"] == kept
    assert corpus.documents() == ["a.xml", "c.xml"]


async def test_removing_a_source_alone_updates_the_output(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    corpus.write("b", "beta")
    await corpus.process()
    (corpus.src / "b.xml").unlink()

    await corpus.process()

    assert set(corpus.ids()) == {"alpha"} and corpus.documents() == ["a.xml"]

    (corpus.src / "a.xml").unlink()  # the last one: a run with nothing to read empties the output

    await corpus.process()

    assert corpus.ids() == {} and corpus.documents() == []


@pytest.mark.parametrize("damage", ["missing", "torn", "no-units"])
async def test_unusable_previous_output_reprocesses_everything(corpus: Corpus, damage: str) -> None:
    corpus.write("a", "alpha")
    corpus.write("b", "beta")
    await corpus.process()
    if damage == "missing":
        corpus.extraction.unlink()
    elif damage == "torn":
        corpus.extraction.write_bytes(corpus.extraction.read_bytes()[:200])
    else:
        corpus.extraction.write_text("{}", encoding="utf-8")

    await corpus.process()

    assert set(corpus.ids()) == {"alpha", "beta"}


async def test_output_from_the_other_extraction_mode_is_not_carried(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    await corpus.process()
    corpus.settings.atomic_extraction = True

    await corpus.process()

    assert corpus.units.saw == [["a.xml"], ["a.xml"]]


async def test_no_resume_processes_everything(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    await corpus.process()
    await corpus.process(resume=False)
    assert corpus.units.saw == [["a.xml"], ["a.xml"]]
    assert set(corpus.ids()) == {"alpha"}


async def test_exact_duplicate_across_runs_keeps_the_reviewed_unit(corpus: Corpus) -> None:
    corpus.write("a", "same rule")
    await corpus.process()
    before = corpus.ids()
    corpus.write("b", "same rule")
    await corpus.process()
    assert corpus.ids() == before


async def test_carried_units_survive_a_retry_from_a_late_checkpoint(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.write("a", "alpha")
    await corpus.process()
    corpus.write("b", "beta")
    real = PipelineOrchestrator._write_output

    async def _die(self, *args):  # noqa: ANN001, ANN002, ANN202
        await real(self, *args)
        raise RuntimeError("killed after writing")

    monkeypatch.setattr(PipelineOrchestrator, "_write_output", _die)
    with pytest.raises(RuntimeError):
        await corpus.process()
    monkeypatch.setattr(PipelineOrchestrator, "_write_output", real)
    corpus.jobs -= 1  # the same queued job is leased again

    await corpus.process()

    assert sorted(u["text"] for u in corpus.output()["units"]) == ["alpha", "beta"]


# ---- run evidence: the merged summary claims only what both runs proved ----


def _tagger(**kw) -> dict:  # noqa: ANN003
    return {"folio_tagger": {"deterministic_iri_path": "active", **kw}}


@pytest.mark.parametrize(
    ("first", "second", "b9", "judged"),
    [
        (_tagger(judge_enabled=True, carried_iris_rejected=0),
         _tagger(judge_enabled=True, carried_iris_rejected=2), True, True),
        (_tagger(judge_enabled=False), _tagger(judge_enabled=True, carried_iris_rejected=2),
         False, False),
        ({}, _tagger(judge_enabled=True, carried_iris_rejected=2), False, None),
        (_tagger(judge_enabled=True, carried_iris_rejected=0), {}, False, None),
    ],
    ids=["both", "neither-in-first", "first-untagged", "second-untagged"],
)
async def test_merged_evidence_is_the_weaker_of_the_runs(
    corpus: Corpus, first: dict, second: dict, b9: bool, judged: bool | None
) -> None:
    from folio_insights.minting.eligibility import RunEvidence

    corpus.write("a", "alpha")
    corpus.units.metadata = first
    await corpus.process()
    corpus.write("b", "beta")
    corpus.units.metadata = second
    await corpus.process()

    evidence = RunEvidence.from_extraction(corpus.output())
    assert (evidence.b9_verified, evidence.judge_enabled) == (b9, judged)


async def test_removing_a_source_keeps_the_evidence_of_the_run_that_made_the_rest(
    corpus: Corpus,
) -> None:
    corpus.units.metadata = _tagger(judge_enabled=True, carried_iris_rejected=0)
    corpus.write("a", "alpha")
    corpus.write("b", "beta")
    await corpus.process()
    (corpus.src / "b.xml").unlink()
    corpus.units.metadata = {}

    await corpus.process()

    assert corpus.output()["summary"]["folio_tagger"]["carried_iris_rejected"] == 0


def test_llm_routes_and_failures_of_both_runs_are_reported() -> None:
    from folio_insights.pipeline.carry_forward import merge_run_evidence

    def llm(model: str, calls: int) -> dict:
        return {"calls": calls, "templates": {f"t-{model}": "h"}, "by_task": [
            {"task": "distiller", "provider": "p", "model": model, "calls": calls, "errors": 0,
             "input_tokens": 1, "output_tokens": 1, "cached_input_tokens": 0}]}

    merged = merge_run_evidence(
        {"llm": llm("new", 2),
         "llm_failures": {"distiller.x": {"attempted": 5, "failed": 1, "unit_ids": ["n1"]}}},
        {"llm": llm("old", 3),
         "llm_failures": {"distiller.x": {"attempted": 9, "failed": 2, "unit_ids": ["o1", "gone"]}}},
        carried_ids={"o1"}, ran=True,
    )

    assert {(r["model"], r["calls"]) for r in merged["llm"]["by_task"]} == {("new", 2), ("old", 3)}
    assert merged["llm"]["calls"] == 5
    assert merged["llm"]["templates"] == {"t-new": "h", "t-old": "h"}
    assert merged["llm_failures"]["distiller.x"] == {
        "attempted": 14, "failed": 2, "unit_ids": ["n1", "o1"]}


# ---- checkpoints in the corpus's default directory (CLI runs) ----


async def test_cli_rerun_sees_a_new_source(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    await corpus.process(queued=False)
    corpus.write("b", "beta")
    await corpus.process(queued=False)
    assert set(corpus.ids()) == {"alpha", "beta"}


async def test_resume_after_a_crash_never_reaches_an_older_runs_checkpoints(
    corpus: Corpus,
) -> None:
    corpus.write("a", "alpha")
    older = InsightsJob(corpus_name="c", source_dir=corpus.src)
    for stage in ("ingestion", "units", "deduplicator"):  # as a run before this fix left them
        PipelineCheckpoint.save(stage, older, corpus.out / "c")

    corpus.units.crash = True
    with pytest.raises(RuntimeError):
        await corpus.process(resume=False, queued=False)
    corpus.units.crash = False
    await corpus.process(queued=False)

    assert set(corpus.ids()) == {"alpha"}


async def test_crashed_run_still_resumes_from_its_own_checkpoint(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    corpus.units.crash = True
    with pytest.raises(RuntimeError):
        await corpus.process(queued=False)
    assert PipelineCheckpoint.has_checkpoint("ingestion", corpus.out / "c")


# ---- a rule that deduplication folded into another source's unit ----


async def test_dropping_a_source_restores_the_duplicate_it_absorbed(corpus: Corpus) -> None:
    corpus.write("a", "same rule")
    corpus.write("b", "same rule")
    corpus.write("c", "gamma")
    await corpus.process()
    kept = corpus.ids()["gamma"]
    assert len(corpus.output()["units"]) == 2
    (corpus.src / "a.xml").unlink()

    await corpus.process()

    assert corpus.ids().keys() == {"same rule", "gamma"} and corpus.ids()["gamma"] == kept
    assert corpus.units.saw[-1] == ["b.xml"]  # only the absorbed source is processed again


async def test_absorption_is_remembered_across_runs(corpus: Corpus) -> None:
    corpus.write("a", "same rule")
    corpus.write("b", "same rule")
    await corpus.process()
    corpus.write("c", "gamma")
    await corpus.process()
    (corpus.src / "a.xml").unlink()

    await corpus.process()

    assert corpus.ids().keys() == {"same rule", "gamma"}


async def test_older_output_without_absorption_records_reprocesses_when_unsure(
    corpus: Corpus,
) -> None:
    corpus.write("a", "same rule")
    corpus.write("b", "same rule")
    await corpus.process()
    output = corpus.output()
    del output["summary"]["absorbed_sources"]
    corpus.extraction.write_text(json.dumps(output), encoding="utf-8")
    (corpus.src / "a.xml").unlink()

    await corpus.process()

    assert corpus.ids().keys() == {"same rule"}


# ---- the seven real stages, and discovery ----


async def test_seven_real_stages_key_units_by_the_recorded_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the model-backed calls are faked; boundary detection sets each ``source_file``."""
    from folio_insights.pipeline.stages.distiller import DistillerStage
    from folio_insights.pipeline.stages.folio_tagger import FolioTaggerStage
    from folio_insights.pipeline.stages.knowledge_classifier import KnowledgeClassifierStage

    async def offline(self, job):  # noqa: ANN001, ANN202
        return job

    for stage in (DistillerStage, FolioTaggerStage, KnowledgeClassifierStage):
        monkeypatch.setattr(stage, "execute", offline)
    monkeypatch.setattr(DeduplicatorStage, "_encode_units", lambda self, units: None)
    monkeypatch.setattr(PipelineOrchestrator, "_run_b5_canary", lambda self: None)
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "a.xml").write_text("<r>Object before the witness answers.</r>", encoding="utf-8")
    settings = Settings(_env_file=None, output_dir=tmp_path / "out")

    first = await PipelineOrchestrator(settings).run(src, "c")
    (src / "sub" / "a.xml").write_text("<r>Move to strike the answer.</r>", encoding="utf-8")
    second = await PipelineOrchestrator(settings).run(src, "c")

    assert len(first.units) == 1
    assert [u.id for u in second.units][:1] == [first.units[0].id]
    assert [u.source_file for u in second.units] == ["c/sources/a.xml", "c/sources/sub/a.xml"]


async def test_discovery_reads_the_new_extraction_and_not_its_last_runs_checkpoints(
    tmp_path: Path,
) -> None:
    from folio_insights.pipeline.discovery.orchestrator import (
        DiscoveryCheckpoint,
        TaskDiscoveryOrchestrator,
    )
    from folio_insights.pipeline.discovery.stages.base import DiscoveryStage

    class _Stage(DiscoveryStage):
        crash = False

        def __init__(self, name: str) -> None:
            self._name = name

        @property
        def name(self) -> str:
            return self._name

        async def execute(self, job):  # noqa: ANN001, ANN202
            if self.crash:
                raise RuntimeError("crash")
            return job

    def extraction(text: str) -> None:
        unit = KnowledgeUnit(text=text, original_span=Span(start=0, end=1, source_file="f"),
                             unit_type=KnowledgeType.ADVICE, source_file="f", confidence=0.9)
        (tmp_path / "c").mkdir(exist_ok=True)
        (tmp_path / "c" / "extraction.json").write_text(
            json.dumps({"units": [unit.model_dump(mode="json")]}), encoding="utf-8")

    stages = [_Stage("one"), _Stage("two")]
    settings = Settings(_env_file=None, output_dir=tmp_path)

    async def discover(resume: bool = True):  # noqa: ANN202
        job = await TaskDiscoveryOrchestrator(settings, stages=stages).run("c", resume=resume)
        return [u.text for u in job.knowledge_units]

    extraction("old")
    assert await discover() == ["old"]
    extraction("new")
    assert await discover() == ["new"]

    # A crashed fresh run must not leave an older run's later checkpoint for the next resume.
    from folio_insights.models.task import DiscoveryJob
    DiscoveryCheckpoint.save("two", DiscoveryJob(corpus_name="c", source_dir=tmp_path),
                             tmp_path / "c")
    stages[1].crash = True
    with pytest.raises(RuntimeError):
        await discover(resume=False)
    stages[1].crash = False
    assert await discover() == ["new"]


def test_carried_units_drop_similarity_notes_that_deduplication_recomputes() -> None:
    from folio_insights.pipeline.carry_forward import CARRIED, EVIDENCE, merge_carried_units
    from folio_insights.pipeline.stages.base import record_lineage

    unit = KnowledgeUnit(text="t", original_span=Span(start=0, end=1, source_file="f"),
                         unit_type=KnowledgeType.ADVICE, source_file="f")
    for action in ("merge", "similar", "similar_group"):
        record_lineage(unit, stage="deduplicator", action=action)
    job = InsightsJob(corpus_name="c", source_dir=Path("."), metadata={
        CARRIED: [unit.model_dump(mode="json")], EVIDENCE: {"summary": {}}})

    merge_carried_units(job)

    assert [e.action for e in job.units[0].lineage] == ["merge"]


async def test_resume_from_an_older_dedup_checkpoint_does_not_claim_nothing_was_absorbed(
    corpus: Corpus,
) -> None:
    corpus.write("a", "alpha")
    unit = KnowledgeUnit(text="alpha", original_span=Span(start=0, end=1, source_file="f"),
                         unit_type=KnowledgeType.ADVICE, source_file="f", confidence=0.9)
    for stage in ("ingestion", "units", "deduplicator"):  # saved before absorption was recorded
        PipelineCheckpoint.save(stage, InsightsJob(corpus_name="c", source_dir=corpus.src,
                                                   units=[unit]), corpus.out / "c")
    await corpus.process(queued=False)
    assert "absorbed_sources" not in corpus.output()["summary"]


# ---- a stopped run resumes only over the files it read ----


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
async def test_a_stopped_run_does_not_resume_over_changed_sources(corpus: Corpus, change: str) -> None:
    corpus.write("a", "alpha")
    corpus.write("b", "beta")
    corpus.units.crash = True
    with pytest.raises(RuntimeError):
        await corpus.process(queued=False)
    corpus.units.crash = False
    if change == "edit":
        corpus.write("a", "alpha two")
    elif change == "add":
        corpus.write("c", "gamma")
    else:
        (corpus.src / "b.xml").unlink()

    await corpus.process(queued=False)

    assert set(corpus.ids()) == {"edit": {"alpha two", "beta"}, "add": {"alpha", "beta", "gamma"},
                                 "remove": {"alpha"}}[change]
    assert "sources_sha256" not in json.dumps(corpus.output())


async def test_a_stopped_run_never_replays_into_another_folder(corpus: Corpus, tmp_path: Path) -> None:
    corpus.write("a", "alpha")
    corpus.units.crash = True
    with pytest.raises(RuntimeError):
        await corpus.process(queued=False)
    corpus.units.crash = False
    corpus.src = tmp_path / "other"
    corpus.src.mkdir()
    corpus.write("b", "beta")

    await corpus.process(queued=False)

    assert set(corpus.ids()) == {"beta"}


# ---- a source that gives no text is reported, and tried again ----


async def test_sources_that_give_no_text_are_named(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    (corpus.src / "broken.xml").write_text("<r>cut off", encoding="utf-8")
    (corpus.src / "blank.xml").write_text("<r> </r>", encoding="utf-8")
    (corpus.src / "sub").mkdir()
    (corpus.src / "sub" / "sheet.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
    (corpus.src / "cut.csv").write_bytes(b"first row,1\n" * 2000 + b"x" * 200_000 + b",2\n")

    await corpus.process()

    assert corpus.documents() == ["a.xml"]
    assert corpus.output()["summary"]["failed_sources"] == {
        "blank.xml": "no text could be read",
        "broken.xml": "could not be read (XMLSyntaxError)",
        "cut.csv": "no text could be read",
        "sub/sheet.xlsx": "no text could be read",
    }

    corpus.write("broken", "beta")  # repaired
    for name in ("blank.xml", "cut.csv", "sub/sheet.xlsx"):
        (corpus.src / name).unlink()
    await corpus.process()
    assert set(corpus.ids()) == {"alpha", "beta"}
    assert "failed_sources" not in corpus.output()["summary"]


async def test_a_source_name_that_is_not_utf8_does_not_lose_the_run(corpus: Corpus) -> None:
    corpus.write("a", "alpha")
    try:
        (corpus.src / os.fsdecode(b"caf\xe9.xml")).write_text("<r>beta</r>", encoding="utf-8")
    except OSError:
        pytest.skip("this file system takes UTF-8 names only")

    await corpus.process()

    assert set(corpus.ids()) == {"alpha"}
    assert list(corpus.output()["summary"]["failed_sources"]) == [r"caf\udce9.xml"]


def test_the_extract_command_lists_sources_it_could_not_read(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    from click.testing import CliRunner

    from folio_insights.cli import cli

    async def fake_run(self, source_dir, corpus_name=None, resume=True, **kw):  # noqa: ANN001, ANN003, ANN202
        return InsightsJob(corpus_name="c", source_dir=source_dir,
                           metadata={"failed_sources": {"scan.pdf": "no text could be read"}})

    corpus.write("a", "alpha")
    monkeypatch.setattr(PipelineOrchestrator, "run", fake_run)
    monkeypatch.setenv("FOLIO_INSIGHTS_QUEUE_DB", str(corpus.tmp / "q.sqlite3"))
    result = CliRunner().invoke(cli, ["extract", str(corpus.src), "-c", "c", "-o", str(corpus.out)])
    assert result.exit_code == 0, result.output
    assert "Files not read:   1\n  scan.pdf: no text could be read\n" in result.output
