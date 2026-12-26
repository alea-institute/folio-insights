"""Tests that need folio-enrich skip only where nobody configured it."""
from __future__ import annotations

from pathlib import Path

import pytest

from folio_insights.config import Settings, get_settings

ENV = "FOLIO_INSIGHTS_FOLIO_ENRICH_PATH"


def test_no_checkout_skips(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest,
) -> None:
    absent = Settings.model_construct(folio_enrich_path=tmp_path / "absent", _fields_set=set())
    monkeypatch.setattr("folio_insights.config.get_settings", lambda: absent)
    with pytest.raises(pytest.skip.Exception, match=ENV):
        request.getfixturevalue("folio_enrich")


def test_a_wrong_configured_path_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest,
) -> None:
    monkeypatch.setenv(ENV, str(tmp_path / "absent"))
    get_settings.cache_clear()
    with pytest.raises(FileNotFoundError, match="absent"):
        request.getfixturevalue("folio_enrich")


def test_a_checkout_runs_the_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest,
) -> None:
    monkeypatch.setenv(ENV, str(tmp_path))
    get_settings.cache_clear()
    request.getfixturevalue("folio_enrich")
