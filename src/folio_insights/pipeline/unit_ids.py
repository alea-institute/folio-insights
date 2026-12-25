"""Give each unit an ID that a later extraction, or another machine, gives it again.

Review decisions and task links store unit IDs. The stages create units with random ones, so
without this step an edited source, or a full reprocess, would orphan every decision on it.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from folio_insights.pipeline.stages.base import InsightsJob

_NAMESPACE = UUID("5d1f6f0e-6a53-5c0b-9a5e-0c6c1f1f4b1d")
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")


def _key(source_file: str, text: str) -> tuple[str, str]:
    """What makes two units the same: their source, and their text less spacing."""
    return (unicodedata.normalize("NFC", source_file),
            " ".join(unicodedata.normalize("NFC", text).split()))


def derived_id(source_file: str, text: str, occurrence: int) -> str:
    """The ID of the ``occurrence``-th unit with this text in this source."""
    return str(uuid5(_NAMESPACE, json.dumps([*_key(source_file, text), occurrence])))


def previous_units(corpus_dir: Path) -> list[dict[str, Any]]:
    """The units of the corpus's last output; none if it cannot be read."""
    try:
        units = json.loads((corpus_dir / "extraction.json").read_text(encoding="utf-8"))["units"]
        return [{"id": u["id"], "source_file": u["source_file"], "text": u["text"]} for u in units]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def settle_unit_ids(job: InsightsJob, previous: list[dict[str, Any]]) -> InsightsJob:
    """Replace random unit IDs by lasting ones, here and wherever the job refers to them.

    A unit that ``previous`` already holds keeps that ID, whatever made it; so decisions made
    before this step existed stay attached.
    """
    known = {u["id"] for u in previous}
    taken = {u.id for u in job.units if u.id in known or not _UUID.fullmatch(u.id)}
    free: dict[tuple[str, str], deque[str]] = defaultdict(deque)
    for old in previous:
        if old["id"] not in taken:
            free[_key(old["source_file"], old["text"])].append(old["id"])

    renamed: dict[str, str] = {}
    seen: Counter[tuple[str, str]] = Counter()
    for unit in job.units:
        if unit.id in taken:
            continue
        key = _key(unit.source_file, unit.text)
        if free[key]:
            new = free[key].popleft()
        else:
            while (new := derived_id(*key, seen[key])) in taken:
                seen[key] += 1
        taken.add(new)
        renamed[unit.id] = new
    if not renamed:
        return job
    body = _UUID.sub(lambda match: renamed.get(match[0], match[0]), job.model_dump_json())
    return type(job).model_validate_json(body)
