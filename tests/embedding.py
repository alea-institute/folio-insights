"""The sentence embedding model for tests, or a stand-in on a machine that cannot load it.

A test that uses the ``embedder`` fixture runs everywhere: with the real model where it loads,
else with ``WordVectors``. A test that says which texts are near uses ``word_vectors``: the
stand-in on every machine, so its answer is known. A test about what the model itself says uses ``real_embedder``,
which skips, with the reason, only where the model is neither cached nor downloadable.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import lru_cache

import numpy as np
import pytest

MODEL = "all-MiniLM-L6-v2"
_LOADERS = (
    "folio_insights.services.boundary.semantic._get_model",
    "folio_insights.services.task_clustering._get_model",
)


class WordVectors:
    """Equal texts get equal vectors, and texts that share words (plural or not) lie closer."""

    def encode(self, texts: str | list[str], **_: object) -> np.ndarray:
        single = isinstance(texts, str)
        out = np.zeros((1 if single else len(texts), 384))
        for row, text in zip(out, [texts] if single else texts, strict=True):
            for word in re.findall(r"\w+", text.lower()) or [text]:
                row[int.from_bytes(hashlib.sha256(word.rstrip("s").encode()).digest()[:4], "big") % 384] += 1
        out /= np.linalg.norm(out, axis=1, keepdims=True)
        return out[0] if single else out


def _load() -> None:
    from sentence_transformers import SentenceTransformer

    SentenceTransformer(MODEL)


def _is_cached() -> bool:
    from huggingface_hub import try_to_load_from_cache

    return isinstance(
        try_to_load_from_cache(f"sentence-transformers/{MODEL}", "config.json"), str)


@lru_cache(maxsize=1)
def missing_model() -> str | None:
    """Why the model cannot load here, or ``None``. A cached copy that fails to load raises."""
    try:
        _load()
    except OSError as exc:
        if _is_cached():
            raise
        return f"the {MODEL} model is not cached here and cannot be downloaded ({type(exc).__name__})"
    return None


@contextmanager
def stand_in() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for loader in _LOADERS:
            patch.setattr(loader, lambda *_a, **_k: WordVectors())
        yield


@contextmanager
def embedder_or_stand_in() -> Iterator[None]:
    with stand_in() if missing_model() else nullcontext():
        yield
