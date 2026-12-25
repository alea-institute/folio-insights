"""The frozen holdout, its manifest, and the held-out report (fi-2 U1 and U3).

The encoders here are fakes that test the scoring. Their figures say nothing about the detector.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner

from folio_insights.models.framework import FrameworkRegistry
from folio_insights.polysemy import holdout_evaluation
from folio_insights.polysemy.cli import polysemy
from folio_insights.polysemy.evaluation_set import SplitError, load_evaluation_split
from folio_insights.polysemy.holdout_evaluation import (
    EvaluationUnavailable,
    LocalEncoder,
    evaluate_holdout,
    load_local_encoder,
)

pytestmark = pytest.mark.polysemy_spike

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = FIXTURES / "r9_v2" / "split-manifest.json"


class _Encoder:
    """Unit vectors from ``axis_of(statement)``: equal axes are identical, others orthogonal."""

    def __init__(self, axis_of) -> None:  # noqa: ANN001
        self.axis_of = axis_of

    def encode(self, axioms, **_):  # noqa: ANN001, ANN003, ANN201
        return np.eye(3)[[self.axis_of(a) for a in axioms]]


@pytest.fixture(scope="module")
def split():  # noqa: ANN201
    return load_evaluation_split(MANIFEST)


def _score(split, separated: set[str]) -> dict:  # noqa: ANN001
    """Score with an encoder that pulls apart the frameworks of the ``separated`` labels only."""
    far = {axiom for case in split.holdout.cases if case.gold in separated
           for axiom in case.senses[sorted(case.senses)[0]]}
    return evaluate_holdout(split, LocalEncoder(_Encoder(lambda a: int(a in far)), "fake")).as_dict()


def test_frozen_split_is_valid_and_uncertified(split) -> None:  # noqa: ANN001
    split.holdout.check_registered(FrameworkRegistry.with_defaults())
    assert split.holdout.certification is None
    gold = {c.id: c.gold for c in split.holdout.cases}
    disputed = [gold[case_id] for case_id in split.manifest.second_label_disagreements]
    assert disputed.count("homonymy") == 1 and disputed.count("polysemy") == 14
    assert {c.disposition.labeler for c in split.holdout.cases} == {"agent"}


def _tampered(tmp_path: Path, change) -> Path:  # noqa: ANN001
    root = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, root)
    manifest = root / "r9_v2" / "split-manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    holdout = root / "r9_v2" / data["holdout"]["path"]
    cases = json.loads(holdout.read_text(encoding="utf-8"))
    rebind = change(data, cases["cases"])
    holdout.write_text(json.dumps(cases), encoding="utf-8")
    if rebind:  # a careful edit that also updates the digest
        from folio_insights.polysemy.labeled_set import load_labeled_set
        data["holdout"]["cases_sha256"] = load_labeled_set(holdout).cases_sha256()
    manifest.write_text(json.dumps(data), encoding="utf-8")
    return manifest


def _edit_statement(_manifest, cases):  # noqa: ANN001, ANN202
    next(iter(cases[0]["senses"].values()))[0] = "A different statement about the same term."


def _drop_case(manifest, cases):  # noqa: ANN001, ANN202
    del manifest["families"][cases.pop()["id"]]
    return True


def _reuse_development_term(_manifest, cases):  # noqa: ANN001, ANN202
    cases[0]["term"] = "Consideration"
    return True


def _repeat_term(_manifest, cases):  # noqa: ANN001, ANN202
    cases[0]["term"] = cases[1]["term"].upper()
    return True


def _repeat_statement(_manifest, cases):  # noqa: ANN001, ANN202
    first, second = (next(iter(c["senses"].values())) for c in cases[:2])
    first[0] = second[0]
    return True


def _reuse_development_statement(_manifest, cases):  # noqa: ANN001, ANN202
    development = json.loads((FIXTURES / "labeled_set.json").read_text(encoding="utf-8"))
    next(iter(cases[0]["senses"].values()))[0] = next(
        iter(development["cases"][0]["senses"].values()))[0]
    return True


def _paraphrase_development_statement(_manifest, cases):  # noqa: ANN001, ANN202
    # Development: "An olographic testament must be entirely written, dated and signed by the testator."
    next(iter(cases[0]["senses"].values()))[0] = (
        "A testator may dispose of property by an olographic testament wholly written, dated, "
        "and signed by hand.")
    return True


def _share_family(manifest, cases):  # noqa: ANN001, ANN202
    manifest["families"][cases[0]["id"]] = manifest["families"][cases[1]["id"]]


def _unseeded_homonym(_manifest, cases):  # noqa: ANN001, ANN202
    next(c for c in cases if c["gold"] == "homonymy")["tbox_disjoint"] = []
    return True


@pytest.mark.parametrize(("change", "message"), [
    (_edit_statement, "do not match the manifest digest"),
    (_drop_case, "gold counts"),
    (_reuse_development_term, "also in development"),
    (_repeat_term, "terms repeat"),
    (_repeat_statement, "statements repeat"),
    (_reuse_development_statement, "statements also in development"),
    (_paraphrase_development_statement, "restate development cases.*u-will-cl-la"),
    (_share_family, "share a semantic family"),
    (_unseeded_homonym, "before Rule 3"),
], ids=lambda v: getattr(v, "__name__", None))
def test_altered_split_is_refused(tmp_path: Path, change, message: str) -> None:  # noqa: ANN001
    with pytest.raises(SplitError, match=message):
        load_evaluation_split(_tampered(tmp_path, change))


def test_detector_that_flags_nothing_is_not_accepted(split) -> None:  # noqa: ANN001
    result = _score(split, set())
    assert result["checks"]["fp_gate_upper_bound"] and result["checks"]["homonym_fp_rate"]
    assert result["polysemy_recall"]["count"] == 0
    assert not result["accepted"]


def test_homonym_errors_are_counted_against_homonyms_only(split) -> None:  # noqa: ANN001
    result = _score(split, {"homonymy"})
    assert (result["homonym_false_positives"]["count"], result["homonym_false_positives"]["of"]) == (50, 50)
    assert result["univocal_false_positives"]["count"] == 0
    assert result["gate"]["n"] == 140 and result["gate"]["false_positives"] == 50
    assert result["homonyms_reaching_rule_3"] == 50
    assert not result["checks"]["homonym_fp_rate"] and not result["accepted"]


def test_perfect_separation_is_accepted_but_stays_provisional(split) -> None:  # noqa: ANN001
    result = _score(split, {"polysemy"})
    eligible = result["polysemy_recall_where_rule_3_applies"]
    # Cases without a stated conflict or enough samples stay misses in overall recall.
    assert eligible["count"] == eligible["of"] < result["polysemy_recall"]["of"] == 45
    assert result["polysemy_recall"]["count"] == eligible["of"]
    assert result["polysemy_recall_where_labelers_agree"]["of"] == 31
    assert result["accepted"] and result["gate"]["status"] == "provisional"


def test_missing_model_is_unavailable_and_never_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import huggingface_hub

    real, calls = huggingface_hub.snapshot_download, []

    def local(repo, **kw):  # noqa: ANN001, ANN003, ANN202
        calls.append(kw)
        return real(repo, cache_dir=tmp_path, **kw)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", local)
    with pytest.raises(EvaluationUnavailable, match="not in the local model cache"):
        load_local_encoder()
    assert calls == [{"local_files_only": True}]


def test_cli_separates_unavailable_from_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable():  # noqa: ANN202
        raise EvaluationUnavailable("no model")

    monkeypatch.setattr(holdout_evaluation, "load_local_encoder", unavailable)
    args = ["gate", "--holdout", str(MANIFEST)]
    missing = CliRunner().invoke(polysemy, args)
    assert missing.exit_code == 3 and "No held-out figure was measured" in missing.output

    monkeypatch.setattr(holdout_evaluation, "load_local_encoder",
                        lambda: LocalEncoder(_Encoder(lambda a: 0), "fake"))
    measured = CliRunner().invoke(polysemy, [*args, "--json"])
    assert measured.exit_code == 0, measured.output
    result = json.loads(measured.output)
    assert result["encoder"] == "fake" and len(result["verdicts"]) == 140
    assert "homonym false positives" in CliRunner().invoke(polysemy, args).output


def test_cli_refuses_both_sets() -> None:
    result = CliRunner().invoke(polysemy, [
        "gate", "--holdout", str(MANIFEST), "--labeled-set", str(FIXTURES / "labeled_set.json")])
    assert result.exit_code == 2 and "alternatives" in result.output
