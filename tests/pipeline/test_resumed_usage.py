"""A run stopped and resumed reports every model it called, as one clean run does."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from folio_insights.config import Settings
from folio_insights.llm.context import LLMRunContext, current_context, use_context
from folio_insights.llm.templates import CLASSIFY, DISTILL
from folio_insights.llm.usage import Usage, UsageRecord
from folio_insights.minting.mapper import extractor_model
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span
from folio_insights.pipeline.orchestrator import PipelineOrchestrator
from folio_insights.pipeline.stages.base import InsightsPipelineStage, record_lineage


class _Calls(InsightsPipelineStage):
    """One model call per stage."""

    def __init__(self, name, task, template, model) -> None:  # noqa: ANN001
        self._name, self.task, self.template, self.model = name, task, template, model
        self.crash = False

    @property
    def name(self) -> str:
        return self._name

    async def execute(self, job):  # noqa: ANN001, ANN202
        if self.crash:
            raise RuntimeError("stopped")
        context = current_context()
        context.templates_used[self.template.id] = self.template.hash
        context.records.append(UsageRecord(
            task=self.task, template_id=self.template.id, template_hash=self.template.hash,
            usage=Usage("openai", self.model, 100, 10)))
        if not job.units:
            job.units = [KnowledgeUnit(id="u", text="u", source_file="f",
                                       original_span=Span(start=0, end=1, source_file="f"),
                                       unit_type=KnowledgeType.ADVICE)]
        record_lineage(job.units[0], self._name, "run", template=self.template)
        return job


async def report(root: Path, stops: list[int]) -> tuple[dict, str]:
    """The usage summary and the minted model of a run stopped before each stage in ``stops``."""
    source = root / "src"
    source.mkdir(parents=True)
    (source / "a.xml").write_text("<r>u</r>", encoding="utf-8")
    settings = Settings(_env_file=None, output_dir=root / "out", corpus_name="c")
    stages = [_Calls("distiller", "distiller", DISTILL, "big"),
              _Calls("knowledge_classifier", "classifier", CLASSIFY, "small"),
              _Calls("last", "classifier", CLASSIFY, "small")]
    for stop in [*stops, None]:
        for i, stage in enumerate(stages):
            stage.crash = i == stop
        with use_context(LLMRunContext()):  # each attempt is a new process
            run = PipelineOrchestrator(settings, stages=stages).run(source, "c")
            if stop is None:
                await run
            else:
                with pytest.raises(RuntimeError):
                    await run
    output = json.loads((root / "out" / "c" / "extraction.json").read_text(encoding="utf-8"))
    unit = KnowledgeUnit(**output["units"][0])
    return output["summary"]["llm"], extractor_model(unit, {"openai:mint"}, output["summary"])


@pytest.mark.parametrize("stops", [[1], [2], [1, 2], [2, 2]])
async def test_a_stopped_run_reports_what_a_clean_one_does(tmp_path: Path, stops: list[int]) -> None:
    assert await report(tmp_path / "stopped", stops) == await report(tmp_path / "clean", [])
