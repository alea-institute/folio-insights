"""Carry unchanged sources' units from the previous extraction into the next one.

Ingestion skips a source whose hash the corpus manifest already records. Those units therefore
come from the previous ``extraction.json``, with their IDs, so review decisions stay attached.

``job.metadata[CARRIED]`` holds the units until deduplication, and ``job.metadata[EVIDENCE]``
holds the previous run's summary until the output is written. Both travel in stage checkpoints,
so a resumed run never depends on an output file that may have changed since.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from folio_insights.models.knowledge_unit import KnowledgeUnit
from folio_insights.pipeline.stages.base import InsightsJob

logger = logging.getLogger(__name__)

CARRIED = "carried_units"
EVIDENCE = "carried_evidence"
UNCHANGED = "sources_unchanged"
REPROCESS = "reprocess_sources"
ABSORBED = "absorbed_sources"


@dataclass(frozen=True)
class PreviousExtraction:
    """The units and run summary of a corpus's last extraction."""

    units: list[KnowledgeUnit]
    summary: dict[str, Any]

    @classmethod
    def load(cls, corpus_dir: Path, *, atomic: bool) -> PreviousExtraction | None:
        """Read ``extraction.json``; None when it is missing, unreadable or the other mode."""
        path = Path(corpus_dir) / "extraction.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            units = [KnowledgeUnit(**u) for u in data["units"]]
            summary = dict(data["summary"])
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("Cannot reuse %s; every source will be processed", path, exc_info=True)
            return None
        if any((u.provenance is not None) != atomic for u in units):
            logger.info("%s used the other extraction mode; every source will be processed", path)
            return None
        return cls(units, summary)

    def reusable(self, unchanged: Iterable[str]) -> set[str]:
        """The unchanged sources whose units are all still present in this output.

        Deduplication may have folded one source's rule into another source's unit. When that
        unit goes, the folded source must be processed again or its rule would vanish.
        """
        keep = set(unchanged)
        absorbed = self.summary.get(ABSORBED)
        while True:
            dropped = [u for u in self.units if u.source_file not in keep]
            if not isinstance(absorbed, dict):  # written before absorbed sources were recorded
                merged = any(e.stage == "deduplicator" and e.action == "merge"
                             for u in dropped for e in u.lineage)
                return set() if merged else keep
            lost = keep & {s for u in dropped for s in absorbed.get(u.id, ())}
            if not lost:
                return keep
            keep -= lost


def merge_carried_units(job: InsightsJob) -> None:
    """Put carried units ahead of the run's own; an exact tie then keeps the older ID."""
    carried = job.metadata.pop(CARRIED, None)
    if carried is None:
        return
    job.metadata[EVIDENCE]["ran"] = bool(job.units)
    units = [KnowledgeUnit(**u) for u in carried]
    for unit in units:  # deduplication records similarity afresh on every run
        unit.lineage = [e for e in unit.lineage if e.stage != "deduplicator"
                        or e.action not in ("similar", "similar_group")]
    job.units = units + job.units


def record_absorbed_sources(job: InsightsJob, before: list[KnowledgeUnit]) -> None:
    """Record which other sources' units deduplication folded into each surviving unit."""
    prior = job.metadata.get(EVIDENCE, {}).get("summary", {}).get(ABSORBED) or {}
    sources = {u.id: {u.source_file, *prior.get(u.id, ())} for u in before}
    refs = {u.id: u.cross_references for u in before}
    survivors = {u.id for u in job.units}
    absorbed: dict[str, list[str]] = {}
    for unit in job.units:
        found = set(sources.get(unit.id, ()))
        todo, seen = list(unit.cross_references), {unit.id}
        while todo:
            other = todo.pop()
            if other in seen or other in survivors or other not in sources:
                continue
            seen.add(other)
            found |= sources[other]
            todo.extend(refs[other])
        if found := found - {unit.source_file}:
            absorbed[unit.id] = sorted(found)
    job.metadata[ABSORBED] = absorbed


def merge_run_evidence(
    new: Mapping[str, Any], old: Mapping[str, Any], *, carried_ids: set[str], ran: bool
) -> dict[str, Any]:
    """Combine two runs' summaries, claiming only what holds for the units of both.

    ``ran`` is False when the new run produced no units of its own; the carried units' evidence
    then stands alone. ``llm.cost`` always describes the latest run.
    """
    merged: dict[str, Any] = {}
    tagger = _merge_tagger(new.get("folio_tagger") or {}, old.get("folio_tagger") or {},
                           carried_ids) if ran else old.get("folio_tagger")
    if tagger:
        merged["folio_tagger"] = tagger
    if llm := merge_llm_usage(new.get("llm") or {}, old.get("llm") or {}):
        merged["llm"] = llm
    if failures := _merge_failures(new.get("llm_failures") or {}, old.get("llm_failures") or {},
                                   carried_ids):
        merged["llm_failures"] = failures
    canaries = [c for c in (old.get("b5_canary"), new.get("b5_canary")) if c]
    if canaries:
        merged["b5_canary"] = next((c for c in canaries if c.get("status") != "ok"), canaries[-1])
    return merged


def _merge_tagger(new: dict, old: dict, carried_ids: set[str]) -> dict[str, Any]:
    merged = {**old, **new}
    # The minter reads these two as proof, so each needs both runs behind it.
    if "carried_iris_rejected" in new and "carried_iris_rejected" in old:
        merged["carried_iris_rejected"] = (new["carried_iris_rejected"]
                                           + old["carried_iris_rejected"])
    else:
        merged.pop("carried_iris_rejected", None)
    if isinstance(new.get("judge_enabled"), bool) and isinstance(old.get("judge_enabled"), bool):
        merged["judge_enabled"] = new["judge_enabled"] and old["judge_enabled"]
    else:
        merged.pop("judge_enabled", None)
    degraded = next((t for t in (new, old) if t and t.get("deterministic_iri_path") != "active"),
                    None)
    if degraded is not None:
        for key in ("deterministic_iri_path", "deterministic_iri_reason"):
            merged[key] = degraded.get(key)
    if "unit_failure_ids" in merged:
        ids = [*new.get("unit_failure_ids", ()),
               *(i for i in old.get("unit_failure_ids", ()) if i in carried_ids)]
        merged.update(unit_failure_ids=ids, unit_failures=len(ids))
    return merged


def merge_llm_usage(new: dict, old: dict) -> dict[str, Any]:
    if not new or not old:
        return new or old
    routes: dict[tuple, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in [*old.get("by_task", ()), *new.get("by_task", ())]:
        route = routes[(row["task"], row["provider"], row["model"])]
        for key, value in row.items():
            if key not in ("task", "provider", "model"):
                route[key] += value
    return {
        **{k: v for k, v in new.items() if k not in ("calls", "by_task", "templates")},
        "calls": new.get("calls", 0) + old.get("calls", 0),
        "by_task": [{"task": t, "provider": p, "model": m, **counts}
                    for (t, p, m), counts in sorted(routes.items())],
        "templates": {**(old.get("templates") or {}), **(new.get("templates") or {})},
    }


def _merge_failures(new: dict, old: dict, carried_ids: set[str]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for path in sorted({*new, *old}):
        n, o = new.get(path, {}), old.get(path, {})
        ids = [*n.get("unit_ids", ()), *(i for i in o.get("unit_ids", ()) if i in carried_ids)]
        merged[path] = {"attempted": n.get("attempted", 0) + o.get("attempted", 0),
                        "failed": len(ids), "unit_ids": ids}
    return merged
