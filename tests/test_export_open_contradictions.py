"""An export calls an open contradiction unresolved."""

from __future__ import annotations

import pytest

from folio_insights.services.owl_serializer import FOLIO_INSIGHTS, OWLSerializer
from folio_insights.services.task_exporter import TaskExporter

TASK = {"id": "t", "label": "T", "folio_iri": "https://folio.openlegalstandard.org/R1"}


@pytest.mark.parametrize(("stored", "shown"), [(None, "unresolved"), ("keep_both", "keep_both")])
def test_a_contradictions_resolution_reads_as_stored(stored: str | None, shown: str) -> None:
    disputes = [{"task_id": "t", "unit_id_a": "a", "unit_id_b": "b", "nli_score": 0.9,
                 "contradiction_type": "full", "resolution": stored}]
    graph = OWLSerializer().build_graph([TASK], {}, {}, disputes, {})
    [note] = graph.objects(None, FOLIO_INSIGHTS.contradictionNote)
    assert f"resolution: {shown})" in str(note)
    html = TaskExporter().export_html([TASK], {}, disputes, {"corpus": "c"})
    assert f"<td>{shown}</td>" in html
