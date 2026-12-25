"""The stand-in for the embedding model replaces it only where the model cannot load."""
from __future__ import annotations

import numpy as np
import pytest

from folio_insights.services import task_clustering
from folio_insights.services.boundary import semantic
from tests import embedding


@pytest.fixture(autouse=True)
def _ask_again():
    embedding.missing_model.cache_clear()
    yield
    embedding.missing_model.cache_clear()


def _refuse() -> None:
    raise OSError("no such file")


def test_an_absent_model_is_replaced_and_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedding, "_load", _refuse)
    monkeypatch.setattr(embedding, "_is_cached", lambda: False)
    assert embedding.MODEL in (embedding.missing_model() or "")
    before = semantic._get_model, task_clustering._get_model
    with embedding.embedder_or_stand_in():
        assert isinstance(semantic._get_model("any"), embedding.WordVectors)
        assert isinstance(task_clustering._get_model(), embedding.WordVectors)
    assert (semantic._get_model, task_clustering._get_model) == before


def test_a_cached_model_that_does_not_load_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedding, "_load", _refuse)
    monkeypatch.setattr(embedding, "_is_cached", lambda: True)
    with pytest.raises(OSError, match="no such file"), embedding.embedder_or_stand_in():
        pass


def test_a_model_that_loads_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedding, "_load", lambda: None)
    before = semantic._get_model, task_clustering._get_model
    with embedding.embedder_or_stand_in():
        assert (semantic._get_model, task_clustering._get_model) == before


def test_word_vectors_compare_texts_by_their_words() -> None:
    same, again, near, far = embedding.WordVectors().encode(
        ["File the motion", "file the motion!", "File the brief", "Depose an expert"])
    assert np.linalg.norm(same) == pytest.approx(1)
    assert same @ again == pytest.approx(1)
    assert same @ again > same @ near > same @ far
