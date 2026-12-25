"""Pure date-window tests for supplied source metadata."""

from datetime import UTC, date, datetime, timedelta

import pytest

from folio_insights.frameworks.valid_time import (
    SourceKind,
    SourceTimeMetadata,
    ValidTimeWindow,
    infer_valid_time,
    statute_windows,
)


@pytest.fixture
def repealed_statute() -> SourceTimeMetadata:
    return SourceTimeMetadata(
        kind="statute",
        effective_date=date(2000, 1, 1),
        amendment_dates=(
            date(2004, 1, 1),
            date(2001, 1, 1),
            date(2003, 1, 1),
            date(2001, 1, 1),
            date(2000, 1, 1),
            date(1999, 1, 1),
        ),
        repeal_date=date(2003, 1, 1),
    )


def test_statute_windows_end_at_repeal(repealed_statute: SourceTimeMetadata) -> None:
    effective = datetime(2000, 1, 1, tzinfo=UTC)
    amendment = datetime(2001, 1, 1, tzinfo=UTC)
    repeal = datetime(2003, 1, 1, tzinfo=UTC)

    first, amended = statute_windows(repealed_statute)

    assert first == ValidTimeWindow(
        start=effective,
        end=amendment,
        evidence=("effective_date=2000-01-01", "next amendment_date=2001-01-01"),
    )
    assert amended == ValidTimeWindow(
        start=amendment,
        end=repeal,
        evidence=("amendment_date=2001-01-01", "repeal_date=2003-01-01"),
    )
    assert not first.contains(amendment)
    assert amended.contains(amendment)
    assert amended.contains(repeal - timedelta(microseconds=1))
    assert not amended.contains(repeal)


@pytest.mark.parametrize("version_date", [date(2001, 1, 1), date(2002, 12, 31)])
def test_infer_valid_time_selects_amended_version(
    repealed_statute: SourceTimeMetadata, version_date: date,
) -> None:
    meta = repealed_statute.model_copy(update={"version_date": version_date})

    assert infer_valid_time(meta) == ValidTimeWindow(
        start=datetime(2001, 1, 1, tzinfo=UTC),
        end=datetime(2003, 1, 1, tzinfo=UTC),
        evidence=(
            "amendment_date=2001-01-01",
            "repeal_date=2003-01-01",
            f"version_date={version_date.isoformat()}",
        ),
    )


@pytest.mark.parametrize("version_date", [date(2003, 1, 1), date(2003, 6, 1)])
def test_infer_valid_time_excludes_repeal_and_later(
    repealed_statute: SourceTimeMetadata, version_date: date,
) -> None:
    meta = repealed_statute.model_copy(update={"version_date": version_date})

    assert infer_valid_time(meta) is None


@pytest.mark.parametrize("kind", ["statute", "regulation", "rules"])
def test_infer_valid_time_defaults_to_latest_supported_version(
    repealed_statute: SourceTimeMetadata, kind: str,
) -> None:
    meta = repealed_statute.model_copy(update={"kind": kind})

    assert infer_valid_time(meta) == ValidTimeWindow(
        start=datetime(2001, 1, 1, tzinfo=UTC),
        end=datetime(2003, 1, 1, tzinfo=UTC),
        evidence=(
            "amendment_date=2001-01-01",
            "repeal_date=2003-01-01",
            "no version_date: latest version",
        ),
    )


@pytest.mark.parametrize("repeal_date", [date(1999, 12, 31), date(2000, 1, 1)])
def test_repeal_at_or_before_effectiveness_leaves_no_version(
    repealed_statute: SourceTimeMetadata, repeal_date: date,
) -> None:
    meta = repealed_statute.model_copy(update={"repeal_date": repeal_date})

    assert statute_windows(meta) == []
    assert infer_valid_time(meta) is None


def test_repeal_ends_original_version_when_no_amendment_precedes_it(
    repealed_statute: SourceTimeMetadata,
) -> None:
    meta = repealed_statute.model_copy(update={"repeal_date": date(2001, 1, 1)})

    assert statute_windows(meta) == [
        ValidTimeWindow(
            start=datetime(2000, 1, 1, tzinfo=UTC),
            end=datetime(2001, 1, 1, tzinfo=UTC),
            evidence=("effective_date=2000-01-01", "repeal_date=2001-01-01"),
        ),
    ]


def test_unrepealed_statute_keeps_its_latest_version_open() -> None:
    meta = SourceTimeMetadata(
        kind="statute",
        effective_date=date(2000, 1, 1),
        amendment_dates=(date(2001, 1, 1),),
    )

    assert infer_valid_time(meta) == ValidTimeWindow(
        start=datetime(2001, 1, 1, tzinfo=UTC),
        evidence=("amendment_date=2001-01-01", "no version_date: latest version"),
    )


@pytest.mark.parametrize(
    "overruled_date",
    [date(1999, 12, 31), date(2000, 1, 1)],
    ids=["before-decision", "on-decision"],
)
def test_overruling_at_or_before_decision_leaves_no_window(overruled_date: date) -> None:
    meta = SourceTimeMetadata(
        kind="case", decision_date=date(2000, 1, 1), overruled_date=overruled_date,
    )

    assert infer_valid_time(meta) is None


@pytest.mark.parametrize("kind", ["restatement", "treatise"])
@pytest.mark.parametrize(
    "superseded_date",
    [date(1999, 12, 31), date(2000, 1, 1)],
    ids=["before-publication-year", "on-publication-year-start"],
)
def test_supersession_at_or_before_publication_start_leaves_no_window(
    kind: SourceKind, superseded_date: date,
) -> None:
    meta = SourceTimeMetadata(
        kind=kind, publication_year=2000, superseded_date=superseded_date,
    )

    assert infer_valid_time(meta) is None


@pytest.mark.parametrize("kind", ["case", "restatement", "treatise"])
@pytest.mark.parametrize("closed", [True, False], ids=["closed", "open-ended"])
def test_historical_window_preserves_evidence_and_boundaries(
    kind: SourceKind, closed: bool,
) -> None:
    start = datetime(2000, 1, 1, tzinfo=UTC)
    later = datetime(2000, 2, 1, tzinfo=UTC)
    end_date = later.date() if closed else None
    if kind == "case":
        meta = SourceTimeMetadata(
            kind=kind, decision_date=start.date(), overruled_date=end_date,
        )
        evidence = ("decision_date=2000-01-01",)
        end_evidence = "overruled_date=2000-02-01"
    else:
        meta = SourceTimeMetadata(kind=kind, publication_year=2000, superseded_date=end_date)
        evidence = ("publication_year=2000",)
        end_evidence = "superseded_date=2000-02-01"

    window = infer_valid_time(meta)

    assert window is not None
    assert window == ValidTimeWindow(
        start=start,
        end=later if closed else None,
        evidence=(*evidence, end_evidence) if closed else evidence,
    )
    assert not window.contains(start - timedelta(microseconds=1))
    assert window.contains(start)
    assert window.contains(later - timedelta(microseconds=1))
    assert window.contains(later) is (not closed)


CLOSING_FIELDS = ["repeal_date", "overruled_date", "superseded_date"]


@pytest.mark.parametrize("field", CLOSING_FIELDS)
def test_unclassified_source_ends_at_its_closing_date(field: str) -> None:
    """``kind`` defaults to "other": a supplied closing date still ends the window."""
    meta = SourceTimeMetadata(**{"effective_date": date(2000, 1, 1), field: date(2010, 1, 1)})

    assert infer_valid_time(meta) == ValidTimeWindow(
        start=datetime(2000, 1, 1, tzinfo=UTC),
        end=datetime(2010, 1, 1, tzinfo=UTC),
        evidence=("effective_date=2000-01-01", f"{field}=2010-01-01"),
    )


@pytest.mark.parametrize("closing", [date(1999, 12, 31), date(2000, 1, 1)])
@pytest.mark.parametrize("field", CLOSING_FIELDS)
def test_unclassified_source_closed_by_its_start_has_no_window(field: str, closing: date) -> None:
    meta = SourceTimeMetadata(**{"effective_date": date(2000, 1, 1), field: closing})

    assert infer_valid_time(meta) is None


def test_earliest_closing_date_wins() -> None:
    meta = SourceTimeMetadata(
        effective_date=date(2000, 1, 1),
        superseded_date=date(2012, 1, 1), repeal_date=date(2010, 1, 1),
    )

    window = infer_valid_time(meta)
    assert window is not None and window.end == datetime(2010, 1, 1, tzinfo=UTC)
    assert window.evidence[-1] == "repeal_date=2010-01-01"


def test_case_known_only_by_effective_date_ends_when_overruled() -> None:
    meta = SourceTimeMetadata(
        kind="case", effective_date=date(2000, 1, 1), overruled_date=date(2010, 1, 1),
    )

    window = infer_valid_time(meta)
    assert window is not None and window.end == datetime(2010, 1, 1, tzinfo=UTC)
