"""Score the detector on the frozen holdout, offline (fi-2 U3).

The FP gate alone cannot judge a Rule 3 change: a detector that flags nothing has no false
positives. This report puts homonym errors and recall beside the gate, each with its own
denominator. Without the embedding model on disk there is no measurement, and nothing here
downloads one: ``load_local_encoder`` raises ``EvaluationUnavailable``.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from folio_insights.polysemy.evaluation_set import EvaluationSplit, reaches_rule_3
from folio_insights.polysemy.fp_audit import wilson_score_interval
from folio_insights.polysemy.labeled_set import (
    AlwaysPolysemyLLM,
    CaseOutcome,
    LabeledSetEvaluation,
    evaluate_labeled_set,
)
from folio_insights.polysemy.tbox import normalize_term
from folio_insights.polysemy.whitelists import HOMONYMS

EMBEDDING_REPO = "sentence-transformers/all-MiniLM-L6-v2"
MAX_HOMONYM_FP_RATE = 0.10
MIN_RECALL = 0.50
_STOPPED_EARLY = {"R1-no-conflict", "R2-insufficient-evidence"}


class EvaluationUnavailable(RuntimeError):
    """A prerequisite is missing, so no figure exists (not a failed gate)."""


@dataclass(frozen=True)
class LocalEncoder:
    model: Any
    identity: str  # recorded in the report


def load_local_encoder() -> LocalEncoder:
    """The detector's embedding model from the local cache only."""
    try:
        from huggingface_hub import snapshot_download

        snapshot = Path(snapshot_download(EMBEDDING_REPO, local_files_only=True))
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(str(snapshot), local_files_only=True)
    except (ImportError, OSError, ValueError) as exc:
        raise EvaluationUnavailable(
            f"{EMBEDDING_REPO} is not in the local model cache ({type(exc).__name__})"
        ) from exc
    return LocalEncoder(model, f"{EMBEDDING_REPO}@{snapshot.name}")


def _rate(hits: int, total: int) -> dict[str, Any]:
    lower, upper = wilson_score_interval(hits, total)
    return {"count": hits, "of": total, "rate": hits / total if total else 0.0,
            "wilson_95": [lower, upper]}


@dataclass(frozen=True)
class HoldoutEvaluation:
    split: EvaluationSplit
    evaluation: LabeledSetEvaluation
    encoder: str

    def _outcomes(self, gold: str) -> list[CaseOutcome]:
        return [o for o in self.evaluation.outcomes if o.gold == gold]

    def as_dict(self) -> dict[str, Any]:
        cases = {c.id: c for c in self.split.holdout.cases}
        homonyms = self._outcomes("homonymy")
        polysemes = self._outcomes("polysemy")
        eligible = [o for o in polysemes if reaches_rule_3(cases[o.case_id])]
        disputed = self.split.manifest.second_label_disagreements
        undisputed = [o for o in polysemes if o.case_id not in disputed]
        unlisted = [o for o in homonyms if normalize_term(o.term) not in HOMONYMS]

        def flagged(outcomes: list[CaseOutcome]) -> dict[str, Any]:
            return _rate(sum(o.detector_decision == "polysemy" for o in outcomes), len(outcomes))

        report = self.evaluation.report
        homonym_errors, recall = flagged(homonyms), flagged(polysemes)
        reached = sum(not _STOPPED_EARLY & set(o.matched_rules) for o in homonyms)
        checks = {
            "fp_gate_upper_bound": report.ci_upper <= report.threshold,
            "homonym_fp_rate": homonym_errors["rate"] <= MAX_HOMONYM_FP_RATE,
            "polysemy_recall": recall["rate"] >= MIN_RECALL,
            "every_homonym_reached_rule_3": reached == len(homonyms),
        }
        return {
            "format": "folio-insights/polysemy-holdout-evaluation/v1",
            "holdout_sha256": self.evaluation.cases_sha256,
            "encoder": self.encoder,
            "llm_label": self.evaluation.llm_label,
            "gate": report.as_dict(),
            "homonym_false_positives": homonym_errors,
            "homonym_false_positives_outside_whitelist": flagged(unlisted),
            "homonyms_reaching_rule_3": reached,
            "univocal_false_positives": flagged(self._outcomes("univocal")),
            "polysemy_recall": recall,
            "polysemy_recall_where_rule_3_applies": flagged(eligible),
            "polysemy_recall_where_labelers_agree": flagged(undisputed),
            "checks": checks,
            "accepted": all(checks.values()),
            "verdicts": {o.case_id: o.detector_decision for o in self.evaluation.outcomes},
        }


def evaluate_holdout(split: EvaluationSplit, encoder: LocalEncoder) -> HoldoutEvaluation:
    """Run the shipped detector on every holdout case; Rule 4 uses the pessimistic fake."""
    evaluation = evaluate_labeled_set(
        split.holdout, llm=AlwaysPolysemyLLM(), encoder=encoder.model)
    return HoldoutEvaluation(split, evaluation, encoder.identity)


__all__ = [
    "EvaluationUnavailable",
    "HoldoutEvaluation",
    "LocalEncoder",
    "evaluate_holdout",
    "load_local_encoder",
]
