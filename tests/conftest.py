"""Shared fixtures for folio-insights tests."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from folio_insights.models.knowledge_unit import (
    ConceptTag,
    KnowledgeType,
    KnowledgeUnit,
    Span,
)
from tests.embedding import embedder_or_stand_in, missing_model, stand_in


# marker -> (environment flag that must be "1", why the marked tests are opt-in)
_OPT_IN_MARKERS = {
    "perf": ("FOLIO_INSIGHTS_PERF", "wall-clock SLO benchmarks are opt-in"),
    "gate5": ("GATE5_REQUIRED", "Gate 5 publishes images to a public registry"),
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for marker, (flag, why) in _OPT_IN_MARKERS.items():
        if os.environ.get(flag) == "1":
            continue
        skip = pytest.mark.skipif(True, reason=f"{why} ({flag}=1)")
        for item in items:
            if item.get_closest_marker(marker) is not None:
                # Show the opt-in reason before benchmark-specific prerequisites.
                item.add_marker(skip, append=False)


@pytest.fixture(autouse=True)
def _isolated_output_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Keep default-settings pipeline runs out of the repo's real ./output dir.

    IngestionStage copies inputs into <output_dir>/<corpus>/sources, so tests
    that rely on the default Settings would otherwise write into the checkout.
    """
    from folio_insights.config import get_settings

    monkeypatch.setenv("FOLIO_INSIGHTS_OUTPUT_DIR", str(tmp_path / "output"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _isolated_corpus_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the governance/corpus CLI's persistent corpus root at a per-test
    temporary directory (Phase 13 U3), never ``~/.folio-insights/corpora``."""
    monkeypatch.setenv("FOLIO_INSIGHTS_CORPUS_ROOT", str(tmp_path / "corpora"))
    yield


@pytest.fixture(autouse=True)
def _api_auth_loopback_open(monkeypatch: pytest.MonkeyPatch):
    """Run the API in ``loopback-open`` mode with in-process test clients counted as local.

    The API's state-changing routes need an operator token (drain plan U5, ``api/auth.py``).
    In-process clients are not real loopback peers: Starlette's ``TestClient`` reports the
    client host ``testclient`` and httpx's ``ASGITransport`` sends the base URL's host
    (``test``, ``api``), so the suite treats every in-process request as local, exactly the
    local-development posture ``loopback-open`` exists for. No operator token is configured.
    ``tests/api/test_auth.py`` restores the real locality check (``real_locality`` fixture)
    and switches modes to test authentication itself.
    """
    from api import auth
    from folio_insights.config import get_settings

    monkeypatch.setenv(auth.AUTH_MODE_ENV, auth.MODE_LOOPBACK_OPEN)
    monkeypatch.delenv(auth.TOKENS_FILE_ENV, raising=False)
    monkeypatch.setattr(auth, "is_local_request", lambda request: True)
    get_settings.cache_clear()
    auth.reset_cache()
    yield
    auth.reset_cache()
    get_settings.cache_clear()


@pytest.fixture
def embedder():
    """The embedding model, or a deterministic stand-in where it cannot load."""
    with embedder_or_stand_in():
        yield


@pytest.fixture
def word_vectors():
    """The stand-in on every machine: for a test that says which texts are near."""
    with stand_in():
        yield


@pytest.fixture
def real_embedder() -> None:
    """For a test of what the model itself says: skip where it cannot load."""
    if why := missing_model():
        pytest.skip(why)


@pytest.fixture
def sample_text_elements() -> list[dict]:
    """Return a list of TextElement-like dicts with various element types."""
    return [
        {
            "text": "Chapter 8: Expert Witnesses",
            "element_type": "heading",
            "section_path": [],
            "page": None,
            "level": 1,
        },
        {
            "text": "Methodology Challenges",
            "element_type": "heading",
            "section_path": ["Chapter 8: Expert Witnesses"],
            "page": None,
            "level": 2,
        },
        {
            "text": "Lock expert into reviewed-document list during deposition.",
            "element_type": "paragraph",
            "section_path": [
                "Chapter 8: Expert Witnesses",
                "Methodology Challenges",
            ],
            "page": None,
            "level": None,
        },
        {
            "text": "Always verify the expert's CV against published records.",
            "element_type": "list_item",
            "section_path": [
                "Chapter 8: Expert Witnesses",
                "Methodology Challenges",
            ],
            "page": None,
            "level": None,
        },
    ]


@pytest.fixture
def sample_knowledge_unit() -> KnowledgeUnit:
    """Return a fully populated KnowledgeUnit instance."""
    return KnowledgeUnit(
        text="Lock expert into reviewed-document list during deposition",
        original_span=Span(start=100, end=162, source_file="chapter8.md"),
        unit_type=KnowledgeType.ADVICE,
        source_file="chapter8.md",
        source_section=["Chapter 8: Expert Witnesses", "Methodology Challenges"],
        folio_tags=[
            ConceptTag(
                iri="https://folio.openlegalstandard.org/RCz1SYWoNDDTDvPr0kSJBq",
                label="Cross-Examination of Witness",
                confidence=0.85,
                extraction_path="entity_ruler",
                branch="Litigation",
            )
        ],
        surprise_score=0.7,
        confidence=0.85,
        content_hash="abc123",
    )


@pytest.fixture
def tmp_source_dir(tmp_path: Path) -> Path:
    """Create a temp directory with sample .md and .txt files."""
    md_file = tmp_path / "chapter1.md"
    md_file.write_text(
        "# Introduction\n\n"
        "This is the opening paragraph of the chapter.\n\n"
        "## Key Concepts\n\n"
        "Understanding the basics is essential.\n",
        encoding="utf-8",
    )

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text(
        "Important note about trial preparation.\n"
        "Always review exhibits before presenting.\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture
def mock_folio_service() -> MagicMock:
    """Provide a mock FolioService with canned search results."""
    mock = MagicMock()
    mock.search_by_label.return_value = [
        (
            MagicMock(
                iri="https://folio.openlegalstandard.org/test123",
                preferred_label="Cross-Examination",
                definition="The questioning of a witness by the opposing party.",
                alternative_labels=["Cross Exam"],
                parent_iris=[],
                branch="Litigation",
            ),
            0.92,
        )
    ]
    mock.get_all_labels.return_value = {"cross-examination": MagicMock()}
    return mock


@pytest.fixture
def folio_enrich() -> None:
    """Skip where no folio-enrich checkout exists; a configured path that is wrong still fails."""
    from folio_insights.config import get_settings
    from folio_insights.services.bridge.folio_bridge import _get_enrich_path

    try:
        _get_enrich_path()
    except FileNotFoundError:
        if "folio_enrich_path" in get_settings().model_fields_set:
            raise
        pytest.skip("no folio-enrich checkout beside this one (set FOLIO_INSIGHTS_FOLIO_ENRICH_PATH)")
