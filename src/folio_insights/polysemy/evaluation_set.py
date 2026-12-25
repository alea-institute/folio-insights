"""The frozen held-out polysemy cases and the manifest that binds them (fi-2 U1).

The 82 cases in ``labeled_set.json`` shaped the detector's thresholds and are exposed, so they
only serve development. The holdout was written separately. ``load_evaluation_split`` refuses a
manifest whose files changed, whose holdout shares a term with development or copies or closely
restates one of its statements, or whose strata fall short of the numbers fixed in advance, so an
edited or thinned holdout can never produce a held-out figure.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from folio_insights.polysemy.labeled_set import (
    GoldLabel,
    LabeledCase,
    LabeledSet,
    load_labeled_set,
)
from folio_insights.polysemy.tbox import normalize_term
from folio_insights.polysemy.whitelists import HOMONYMS

# fi-2 plan, assumptions A1 and A2.
GOLD_COUNTS = {"homonymy": 50, "polysemy": 45, "univocal": 45}
MIN_UNLISTED_HOMONYMS = 35
MIN_CIVIL_COMMON = 30
_CIVIL = "us.louisiana.civil_code"
_COMMON = {"us.common_law", "uk.england.common_law"}

# Two statements that share at least this part of their content words say the same thing.
MAX_WORD_OVERLAP = 0.5
_WORDS_WITHOUT_CONTENT = frozenset(
    "a an and another any are as at be been by can for from had has have her his if in is it its "
    "may must no not of on one only or other shall that the their then there these this those to "
    "under was were when which who whose will with".split())


class SplitError(ValueError):
    """The manifest and its case files cannot support a held-out claim."""


class Partition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str = Field(min_length=1)  # relative to the manifest
    cases_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SplitManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["folio-insights/polysemy-evaluation-split/v1"]
    development: Partition
    holdout: Partition
    families: dict[str, str]  # holdout case ID -> semantic family, one case each
    # Cases where a second labeler, blind to the gold labels, chose differently. Gold stands.
    second_label_disagreements: dict[str, GoldLabel] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    # Every scored run of this holdout. Once a result informs a detector change, the holdout is
    # exposed and the next change needs a new one.
    exposure: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class EvaluationSplit:
    manifest: SplitManifest
    development: LabeledSet
    holdout: LabeledSet


def reaches_rule_3(case: LabeledCase) -> bool:
    """True when Rules 1 and 2 let the case through: a stated conflict, three samples a side."""
    return bool(case.tbox_disjoint) and all(len(axioms) >= 3 for axioms in case.senses.values())


def _statements(labeled: LabeledSet) -> Counter[str]:
    return Counter(" ".join(axiom.casefold().split())
                   for case in labeled.cases for axioms in case.senses.values() for axiom in axioms)


def _content_words(statement: str) -> frozenset[str]:
    """The statement's words without function words or common endings."""
    words = re.findall(r"[a-z]+", statement.casefold())
    return frozenset(re.sub(r"(?<=[a-z]{3})(ing|ed|es|s|ly)$", "", word)
                     for word in words if word not in _WORDS_WITHOUT_CONTENT)


def _restatements(development: LabeledSet, holdout: LabeledSet) -> list[str]:
    """Pairs of cases, one from each set, that hold nearly the same statement."""
    def words(labeled: LabeledSet) -> list[tuple[str, frozenset[str]]]:
        return [(case.id, _content_words(axiom)) for case in labeled.cases
                for axioms in case.senses.values() for axiom in axioms]

    known = words(development)
    return sorted({f"{held_id} ~ {known_id}" for held_id, held in words(holdout)
                   for known_id, dev in known
                   if held and len(held & dev) >= MAX_WORD_OVERLAP * len(held | dev)})


def _problems(manifest: SplitManifest, development: LabeledSet, holdout: LabeledSet) -> list[str]:
    found: list[str] = []
    for name, part, labeled in (("development", manifest.development, development),
                                ("holdout", manifest.holdout, holdout)):
        if labeled.cases_sha256() != part.cases_sha256:
            found.append(f"the {name} cases do not match the manifest digest")

    terms = Counter(normalize_term(c.term) for c in holdout.cases)
    if repeated := sorted(t for t, n in terms.items() if n > 1):
        found.append(f"holdout terms repeat: {repeated}")
    if shared := sorted(set(terms) & {normalize_term(c.term) for c in development.cases}):
        found.append(f"holdout terms also in development: {shared}")
    statements = _statements(holdout)
    if repeated := sorted(s for s, n in statements.items() if n > 1):
        found.append(f"holdout statements repeat: {repeated}")
    if shared := sorted(set(statements) & set(_statements(development))):
        found.append(f"holdout statements also in development: {shared}")
    if restated := _restatements(development, holdout):
        found.append(f"holdout cases restate development cases: {restated}")
    if set(manifest.families) != {c.id for c in holdout.cases}:
        found.append("the manifest does not name a family for exactly the holdout cases")
    if len(set(manifest.families.values())) != len(manifest.families):
        found.append("two holdout cases share a semantic family")

    if unknown := sorted(set(manifest.second_label_disagreements) - {c.id for c in holdout.cases}):
        found.append(f"second labels for unknown cases: {unknown}")

    gold = Counter(c.gold for c in holdout.cases)
    if gold != GOLD_COUNTS:
        found.append(f"holdout gold counts are {dict(sorted(gold.items()))}, not {GOLD_COUNTS}")
    homonyms = [c for c in holdout.cases if c.gold == "homonymy"]
    if blocked := sorted(c.id for c in homonyms if not reaches_rule_3(c)):
        found.append(f"homonym cases that Rules 1 and 2 stop before Rule 3: {blocked}")
    if sum(normalize_term(c.term) not in HOMONYMS for c in homonyms) < MIN_UNLISTED_HOMONYMS:
        found.append(f"fewer than {MIN_UNLISTED_HOMONYMS} homonyms are outside the whitelist")
    civil = sum(_CIVIL in c.senses and bool(_COMMON & set(c.senses)) for c in holdout.cases)
    if civil < MIN_CIVIL_COMMON:
        found.append(f"only {civil} cases pair Louisiana with a common-law framework")
    return found


def load_evaluation_split(manifest_path: Path) -> EvaluationSplit:
    """Load and verify a split; ``SplitError`` names every problem found."""
    root = Path(manifest_path).parent
    try:
        manifest = SplitManifest.model_validate_json(
            Path(manifest_path).read_text(encoding="utf-8"))
        development = load_labeled_set(root / manifest.development.path)
        holdout = load_labeled_set(root / manifest.holdout.path)
    except (OSError, ValueError) as exc:
        raise SplitError(f"cannot read the evaluation split: {exc}") from exc
    if problems := _problems(manifest, development, holdout):
        raise SplitError("; ".join(problems))
    return EvaluationSplit(manifest, development, holdout)


__all__ = [
    "EvaluationSplit",
    "Partition",
    "SplitError",
    "SplitManifest",
    "load_evaluation_split",
    "reaches_rule_3",
]
