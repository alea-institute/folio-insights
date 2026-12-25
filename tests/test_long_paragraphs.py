"""A long paragraph is refined however the blank line before it is written."""
from __future__ import annotations

import pytest

from folio_insights.pipeline.stages.base import InsightsJob
from folio_insights.pipeline.stages.boundary_detection import BoundaryDetectionStage
from folio_insights.pipeline.stages.ingestion import _parse_plaintext_elements
from folio_insights.pipeline.stages.structure_parser import StructureParserStage

LONG = "The witness must answer each question that counsel asks on cross. " * 20


@pytest.mark.parametrize("blank", ["\n\n", "\n \n", "\n\t\n"])
@pytest.mark.parametrize("start", ["", "However, "])
async def test_a_long_paragraph_is_refined_after_any_blank_line(
    monkeypatch: pytest.MonkeyPatch, blank: str, start: str
) -> None:
    refined: list[str] = []

    async def refine(self, amb):  # noqa: ANN001, ANN202
        refined.append(amb.text)
        return [amb]

    monkeypatch.setattr(BoundaryDetectionStage, "_refine_ambiguous", refine)
    text = f"A short first paragraph.{blank}{start}{LONG}"
    job = InsightsJob(corpus_name="c", source_dir="s", metadata={
        "ingested": {"f": {"text": text, "elements": _parse_plaintext_elements(text)}}})
    job = await BoundaryDetectionStage().execute(await StructureParserStage().execute(job))
    assert refined == [(start + LONG).strip()]
    assert [u.text for u in job.units] == ["A short first paragraph.", (start + LONG).strip()]
