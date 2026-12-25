"""Valid-time windows from supplied source metadata (Phase 9 U2, KTD12).

Frameworks are not versioned by year; a shard carries the window in which
its content held. Windows come ONLY from metadata the caller supplies —
statutory effective and amendment dates, case decision dates, publication
years — and every window records the evidence it rests on. Inference from
free text is deferred (plan scope).

* **statute / regulation / rules** — the version in force at ``version_date``
  (or the latest supported version when none is given). Amendments before
  repeal mark version boundaries. A repeal date closes the final window.
* **case** — ``[decision_date, overruled_date)``.
* **restatement / treatise** — ``[1 January of publication_year, superseded_date)``.
* **anything else** (the default kind, or a kind without its own start date) —
  ``[effective_date, earliest supplied repeal, overruling or supersession)``.

All instants are tz-aware UTC midnights. Windows are half-open ``[start, end)``,
matching ``temporal.query_as_of``. A closing date on or before the start leaves
no window.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceKind = Literal["statute", "regulation", "rules", "case", "restatement", "treatise", "other"]


class ValidTimeWindow(BaseModel):
    """A half-open valid-time window and the metadata it was derived from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: datetime | None = None
    end: datetime | None = None
    evidence: tuple[str, ...] = ()

    def contains(self, at: datetime) -> bool:
        return (self.start is None or self.start <= at) and (self.end is None or at < self.end)


class SourceTimeMetadata(BaseModel):
    """Dates the caller knows about a source (never parsed from its text)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SourceKind = "other"
    effective_date: date | None = None
    amendment_dates: tuple[date, ...] = ()
    repeal_date: date | None = None
    version_date: date | None = None
    decision_date: date | None = None
    overruled_date: date | None = None
    publication_year: int | None = Field(default=None, ge=1000, le=9999)
    superseded_date: date | None = None


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def statute_windows(meta: SourceTimeMetadata) -> list[ValidTimeWindow]:
    """Every consecutive version window of an enacted text, oldest first."""
    effective = meta.effective_date
    repeal = meta.repeal_date
    if effective is None or (repeal is not None and repeal <= effective):
        return []
    starts = [("effective_date", effective)] + [
        ("amendment_date", amendment)
        for amendment in sorted(set(meta.amendment_dates))
        if amendment > effective and (repeal is None or amendment < repeal)
    ]
    out: list[ValidTimeWindow] = []
    for i, (label, start) in enumerate(starts):
        evidence = [f"{label}={start.isoformat()}"]
        if i + 1 < len(starts):
            nxt = starts[i + 1][1]
            end: date | None = nxt
            evidence.append(f"next amendment_date={nxt.isoformat()}")
        elif repeal is not None:
            end = repeal
            evidence.append(f"repeal_date={repeal.isoformat()}")
        else:
            end = None
        out.append(ValidTimeWindow(start=_utc(start), end=None if end is None else _utc(end),
                                   evidence=tuple(evidence)))
    return out


def infer_valid_time(meta: SourceTimeMetadata) -> ValidTimeWindow | None:
    """The window a shard extracted from this source holds in, or ``None``
    when the metadata supports none."""
    if meta.kind in ("statute", "regulation", "rules"):
        windows = statute_windows(meta)
        if not windows:
            return None
        if meta.version_date is None:
            chosen = windows[-1]
            return chosen.model_copy(
                update={"evidence": (*chosen.evidence, "no version_date: latest version")}
            )
        at = _utc(meta.version_date)
        for window in windows:
            if window.contains(at):
                return window.model_copy(
                    update={"evidence": (*window.evidence,
                                         f"version_date={meta.version_date.isoformat()}")}
                )
        return None
    if meta.kind == "case" and meta.decision_date is not None:
        evidence = [f"decision_date={meta.decision_date.isoformat()}"]
        end = None
        if meta.overruled_date is not None:
            if meta.overruled_date <= meta.decision_date:
                return None
            end = _utc(meta.overruled_date)
            evidence.append(f"overruled_date={meta.overruled_date.isoformat()}")
        return ValidTimeWindow(start=_utc(meta.decision_date), end=end, evidence=tuple(evidence))
    if meta.kind in ("restatement", "treatise") and meta.publication_year is not None:
        publication_start = date(meta.publication_year, 1, 1)
        evidence = [f"publication_year={meta.publication_year}"]
        end = None
        if meta.superseded_date is not None:
            if meta.superseded_date <= publication_start:
                return None
            end = _utc(meta.superseded_date)
            evidence.append(f"superseded_date={meta.superseded_date.isoformat()}")
        return ValidTimeWindow(
            start=_utc(publication_start), end=end, evidence=tuple(evidence)
        )
    if meta.effective_date is not None:
        evidence = [f"effective_date={meta.effective_date.isoformat()}"]
        end = None
        closings = [
            (closing, label) for label, closing in (
                ("repeal_date", meta.repeal_date),
                ("overruled_date", meta.overruled_date),
                ("superseded_date", meta.superseded_date),
            ) if closing is not None
        ]
        if closings:
            closing, label = min(closings)
            if closing <= meta.effective_date:
                return None
            end = _utc(closing)
            evidence.append(f"{label}={closing.isoformat()}")
        return ValidTimeWindow(start=_utc(meta.effective_date), end=end, evidence=tuple(evidence))
    return None


__all__ = [
    "SourceKind",
    "SourceTimeMetadata",
    "ValidTimeWindow",
    "infer_valid_time",
    "statute_windows",
]
