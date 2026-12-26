"""Every task in the JSON-LD export has an ID, with or without a FOLIO concept."""

from __future__ import annotations

from folio_insights.services.jsonld_builder import JSONLDBuilder


def test_a_task_without_a_folio_concept_has_the_id_its_subtasks_name() -> None:
    tasks = [{"id": "a", "label": "A", "folio_iri": None, "parent_task_id": None},
             {"id": "b", "label": "B", "folio_iri": None, "parent_task_id": "a"},
             {"id": "c", "label": "C", "folio_iri": "https://folio.example/C", "parent_task_id": "a"}]
    iris = {"a": "https://folio.example/made-a", "b": "https://folio.example/made-b",
            "c": "https://folio.example/C"}
    a, b, c = JSONLDBuilder().build_all_chunks(tasks, {}, iris)
    assert [chunk["@id"] for chunk in (a, b, c)] == list(iris.values())
    assert [s["@id"] for s in a["fi:subtasks"]] == [b["@id"], c["@id"]]
    assert b["rdfs:subClassOf"] == c["rdfs:subClassOf"] == {"@id": a["@id"]}
