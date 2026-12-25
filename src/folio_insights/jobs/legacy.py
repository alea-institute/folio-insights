"""One-time import of the pre-queue JSON job files (Phase 10 U2).

Before the durable queue, the API kept one ``ProcessingJob`` JSON file per corpus in
``<output>/.jobs/`` (``<corpus>.json`` for extraction, ``<corpus>_discovery.json`` for
discovery). :func:`import_legacy_jobs` copies them into the queue as display-only records so job
history survives the cutover. It is explicit (CLI ``folio-insights jobs import-legacy``), never
automatic, and idempotent (each file's job id is its idempotency key).

A legacy job that was ``pending`` or ``processing`` had been orphaned by the very restart the
queue now survives; it has no payload to resume from, so it imports as ``failed`` with that
reason.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from folio_insights.jobs.queue import JobStatus, QueueError, SQLiteJobQueue

_STATUS = {
    "pending": JobStatus.FAILED,
    "processing": JobStatus.FAILED,
    "completed": JobStatus.SUCCEEDED,
    "failed": JobStatus.FAILED,
    "cancelled": JobStatus.CANCELLED,
}
ORPHANED = "orphaned: the process running this job stopped before the durable queue existed"


def _ts(iso: str | None) -> float:
    """A legacy timestamp, or 0.0 (the epoch) when it is missing or malformed."""
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except (TypeError, ValueError):
        return 0.0


def _counter(value: object, name: str) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            return int(value)
        except ValueError:
            pass
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ValueError(f"{name} must be an integer")


def _text(value: object, name: str) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise ValueError(f"{name} must be a string")


def _activity_events(activity_log: object) -> list[tuple[float, str, str]]:
    if activity_log is None:
        return []
    if not isinstance(activity_log, list):
        raise ValueError("activity_log must be an array")
    events = []
    for index, entry in enumerate(activity_log):
        if not isinstance(entry, dict):
            raise ValueError(f"activity_log[{index}] must be an object")
        events.append(
            (_ts(entry.get("timestamp")), str(entry.get("stage", "")), str(entry.get("message", "")))
        )
    return events


def import_legacy_jobs(jobs_dir: Path, queue: SQLiteJobQueue) -> list[dict[str, str]]:
    """Import every ``*.json`` job file in ``jobs_dir``. Returns one outcome row per file."""
    out: list[dict[str, str]] = []
    for path in sorted(Path(jobs_dir).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            job_id = str(data["id"]).replace("-", "")
            corpus_key = str(data["corpus_id"])
            legacy_status = str(data.get("status", "failed"))
            progress_pct = _counter(data.get("progress_pct"), "progress_pct")
            if not -(2**63) <= progress_pct < 2**63:
                raise ValueError("progress_pct exceeds SQLite integer range")
            total_units = _counter(data.get("total_units"), "total_units")
            events = _activity_events(data.get("activity_log"))
            current_stage = _text(data.get("current_stage"), "current_stage")
            error = _text(data.get("error"), "error")
            # An escaped lone surrogate parses, but SQLite cannot store it.
            json.dumps(data, ensure_ascii=False).encode("utf-8")
        except (OSError, json.JSONDecodeError, UnicodeError, KeyError) as exc:
            out.append({"file": path.name, "outcome": f"skipped ({type(exc).__name__})"})
            continue
        except ValueError as exc:
            out.append({"file": path.name, "outcome": f"skipped ({exc})"})
            continue
        if corpus_key.endswith("_discovery"):
            kind, corpus = "discover", corpus_key[: -len("_discovery")]
        else:
            kind, corpus = "extract", corpus_key
        status = _STATUS.get(legacy_status, JobStatus.FAILED)
        if legacy_status in ("pending", "processing"):
            error = ORPHANED
        try:
            queue.import_snapshot(
                job_id=job_id,
                kind=kind,
                corpus_id=corpus,
                status=status,
                created_at=_ts(data.get("created_at")),
                updated_at=_ts(data.get("updated_at")),
                current_stage=current_stage,
                progress_pct=progress_pct,
                result={"total_units": total_units},
                error=error,
                events=events,
                idempotency_key=f"legacy:{job_id}",
            )
        except QueueError as exc:
            out.append({"file": path.name, "outcome": f"skipped ({exc})"})
            continue
        out.append({"file": path.name, "outcome": f"imported as {kind}/{status.value}"})
    return out
