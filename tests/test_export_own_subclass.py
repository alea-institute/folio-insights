"""No exported class is a subclass of itself."""

from __future__ import annotations

from rdflib import URIRef
from rdflib.namespace import RDFS

from folio_insights.services.jsonld_builder import JSONLDBuilder
from folio_insights.services.owl_serializer import OWLSerializer

A, B = "https://folio.openlegalstandard.org/RA", "https://folio.openlegalstandard.org/RB"


def test_a_task_and_its_parent_may_name_one_concept() -> None:
    tasks = [{"id": "p", "label": "P", "folio_iri": A, "parent_task_id": None},
             {"id": "same", "label": "Same", "folio_iri": A, "parent_task_id": "p"},
             {"id": "other", "label": "Other", "folio_iri": B, "parent_task_id": "same"}]
    iris = {t["id"]: t["folio_iri"] for t in tasks}
    graph = OWLSerializer().build_graph(tasks, {}, iris, [], {})
    assert list(graph.subject_objects(RDFS.subClassOf)) == [(URIRef(B), URIRef(A))]
    chunks = JSONLDBuilder().build_all_chunks(tasks, {}, iris)
    assert [c.get("rdfs:subClassOf") for c in chunks] == [None, None, {"@id": A}]
