"""Unit IDs: review decisions and task links store them, so a new extraction must keep them."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from folio_insights.config import Settings
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span, StageEvent
from folio_insights.pipeline.orchestrator import PipelineOrchestrator
from folio_insights.pipeline.stages.base import InsightsJob, InsightsPipelineStage
from folio_insights.pipeline.stages.ingestion import IngestionStage


class _Sentences(InsightsPipelineStage):
    """One unit per sentence, with a random ID as in production; each refers to the first."""

    name = "sentences"

    async def execute(self, job: InsightsJob) -> InsightsJob:
        job.units = [
            KnowledgeUnit(text=text.strip(), original_span=Span(start=0, end=1, source_file=key),
                          unit_type=KnowledgeType.ADVICE, source_file=key)
            for key, data in job.metadata.get("ingested", {}).items()
            for text in data["text"].split(".") if text.strip()
        ]
        first = job.units[0].id
        for unit in job.units[1:]:
            unit.cross_references = [first]
            unit.lineage = [StageEvent(stage="s", action="a", detail=f"similar_to={first};x")]
        job.metadata["absorbed_sources"] = {first: ["other.xml"]}
        return job


async def extract(root: Path, text: str, *, resume: bool = True) -> list[dict]:
    source = root / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "a.xml").write_text(f"<r>{text}</r>", encoding="utf-8")
    settings = Settings(_env_file=None, output_dir=root / "out", corpus_name="c")
    stages = [IngestionStage(settings), _Sentences()]
    await PipelineOrchestrator(settings, stages=stages).run(source, "c", resume=resume)
    output = json.loads((root / "out" / "c" / "extraction.json").read_text(encoding="utf-8"))
    first = output["units"][0]["id"]
    for unit in output["units"][1:]:
        assert unit["cross_references"] == [first]
        assert unit["lineage"][0]["detail"] == f"similar_to={first};x"
    assert output["summary"]["absorbed_sources"] == {first: ["other.xml"]}
    return output["units"]


def ids(units: list[dict]) -> dict[str, str]:
    return {u["text"]: u["id"] for u in units}


async def test_an_edit_changes_only_the_edited_units_id(tmp_path: Path) -> None:
    before = ids(await extract(tmp_path, "Ask short questions. Never ask why. Stop early"))
    after = ids(await extract(tmp_path, "Ask short questions. Never ask how. Stop early"))
    assert after["Ask short questions"] == before["Ask short questions"]
    assert after["Stop early"] == before["Stop early"]
    assert after["Never ask how"] not in before.values()


async def test_processing_everything_again_keeps_every_id(tmp_path: Path) -> None:
    before = ids(await extract(tmp_path, "One. Two"))
    assert ids(await extract(tmp_path, "One. Two", resume=False)) == before


async def test_two_machines_give_the_same_ids(tmp_path: Path) -> None:
    units = await extract(tmp_path / "here", "One. Two. One")
    assert len({u["id"] for u in units}) == 3
    there = await extract(tmp_path / "there", "One. Two. One")
    assert [u["id"] for u in there] == [u["id"] for u in units]


async def test_ids_from_an_older_version_stay(tmp_path: Path) -> None:
    await extract(tmp_path, "One. Two")
    path = tmp_path / "out" / "c" / "extraction.json"
    old = "0b7c9a52-3a53-4a0c-9f43-1f0a4c1d2e3f"
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(data).replace(data["units"][1]["id"], old), encoding="utf-8")
    assert ids(await extract(tmp_path, "One. Two. Three"))["Two"] == old


def test_the_derived_id_is_the_same_in_every_process() -> None:
    from folio_insights.pipeline.unit_ids import derived_id

    known = derived_id("c/sources/caf\u00e9.md", "Never  ask why.", 0)
    assert known == derived_id("c/sources/cafe\u0301.md", "Never ask why.", 0)  # macOS file name
    code = ("from folio_insights.pipeline.unit_ids import derived_id;"
            "print(derived_id('c/sources/caf\\u00e9.md', 'Never ask why.', 0))")
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={**os.environ, "PYTHONHASHSEED": "7"})
    assert run.stdout.strip() == known == "a7c3d7dc-e8e9-5410-a847-3584a54bba5a"


class _Tagger(_Sentences):
    """Reports a failed call for every unit whose text is in ``failing``."""

    failing: tuple[str, ...] = ()

    async def execute(self, job: InsightsJob) -> InsightsJob:
        job = await super().execute(job)
        failed = [u.id for u in job.units if u.text in self.failing]
        job.metadata["folio_tagger"] = {
            "unit_failures": len(failed), "unit_failure_ids": failed,
            "deterministic_iri_path": "active"}
        job.metadata["llm_failures"] = {
            "tagger.tag": {"attempted": len(job.units), "failed": len(failed), "unit_ids": failed}}
        return job


async def test_a_unit_that_now_succeeds_is_not_reported_as_failed(tmp_path: Path) -> None:
    """A unit processed again gets its old ID back, but not its old failure."""
    source = tmp_path / "src"
    source.mkdir()
    settings = Settings(_env_file=None, output_dir=tmp_path / "out", corpus_name="c")
    tagger = _Tagger()

    async def run(a: str, *failing: str) -> tuple[dict[str, str], dict]:
        (source / "a.xml").write_text(f"<r>{a}</r>", encoding="utf-8")
        tagger.failing = failing
        await PipelineOrchestrator(settings, stages=[IngestionStage(settings), tagger]).run(source, "c")
        output = json.loads((tmp_path / "out" / "c" / "extraction.json").read_text(encoding="utf-8"))
        return ids(output["units"]), output["summary"]

    (source / "b.xml").write_text("<r>Bee</r>", encoding="utf-8")  # unchanged, so carried forward
    before, _ = await run("One. Two", "One", "Bee")
    after, summary = await run("One. Three")

    assert after["One"] == before["One"]
    assert summary["folio_tagger"]["unit_failure_ids"] == [before["Bee"]]
    assert summary["llm_failures"]["tagger.tag"]["unit_ids"] == [before["Bee"]]
