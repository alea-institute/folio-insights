"""Offline tests for the polysemy gate's JSON output."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner

from folio_insights.polysemy import labeled_set
from folio_insights.polysemy.cli import polysemy
from folio_insights.polysemy.detector import RuleVerdict

pytestmark = pytest.mark.polysemy_spike

OUTCOMES = (
    labeled_set.CaseOutcome("a", "term-a", "homonymy", "polysemy", ("R1-R2-R3-pass",), 0.9, True),
    labeled_set.CaseOutcome("b", "term-b", "homonymy", "polysemy", ("R4", "R3"), 0.9, True),
    labeled_set.CaseOutcome("c", "term-c", "homonymy", "homonymy", ("R3", "R4", "R3"), 0.9, False),
    labeled_set.CaseOutcome("d", "term-d", "polysemy", "uncertain", (), 0.0, False),
    labeled_set.CaseOutcome("e", "term-e", "polysemy", "polysemy", ("R1-R2-R3-pass",), 0.9, False),
    labeled_set.CaseOutcome("f", "term-f", "univocal", "coincidence", (), 0.0, False),
)


@pytest.fixture
def fake_labeled_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def detect(case: labeled_set.LabeledCase, *, llm: labeled_set.AlwaysPolysemyLLM) -> RuleVerdict:
        outcome = next(outcome for outcome in OUTCOMES if outcome.case_id == case.id)
        return RuleVerdict(
            decision=outcome.detector_decision,
            rule_confidence=0.9,
            matched_rules=list(outcome.matched_rules),
            evidence_score=outcome.evidence_score,
        )

    monkeypatch.setattr(labeled_set, "detect_case", detect)
    labeled = labeled_set.LabeledSet(
        format=labeled_set.LABELED_SET_FORMAT,
        cases=tuple(
            labeled_set.LabeledCase(
                id=outcome.case_id,
                term=outcome.term,
                gold=outcome.gold,
                senses={"us.common_law": ("sense A",), "us.louisiana.civil_code": ("sense B",)},
                disposition=labeled_set.CaseDisposition(
                    labeler="agent",
                    decision="accept" if outcome.gold == "polysemy" else "reject",
                    rationale="Synthetic gold label",
                ),
            )
            for outcome in OUTCOMES
        ),
    )
    path = tmp_path / "cases.json"
    path.write_text(labeled.model_dump_json(), encoding="utf-8")
    return path


def test_rule_breakdown_reconciles(fake_labeled_set: Path) -> None:
    evaluation = labeled_set.evaluate_labeled_set(labeled_set.load_labeled_set(fake_labeled_set))
    assert evaluation.outcomes == OUTCOMES
    payload = evaluation.as_dict()
    rows = payload["breakdown"]
    assert [
        (row["gold"], row["matched_rules"], row["samples"], row["false_positives"],
         row["false_negatives"])
        for row in rows
    ] == [
        ("homonymy", ["R1-R2-R3-pass"], 1, 1, 0),
        ("homonymy", ["R3", "R4"], 2, 1, 0),
        ("polysemy", [], 1, 0, 1),
        ("polysemy", ["R1-R2-R3-pass"], 1, 0, 0),
        ("univocal", [], 1, 0, 0),
    ]
    assert payload["totals"] == {
        "samples": evaluation.report.n,
        "false_positives": evaluation.report.false_positives,
        "false_negatives": evaluation.false_negatives,
    }
    for metric, total in payload["totals"].items():
        assert sum(row[metric] for row in rows) == total

    reversed_evaluation = replace(evaluation, outcomes=OUTCOMES[::-1])
    assert reversed_evaluation.as_dict() == payload


def test_gate_json_reuses_the_evaluation(fake_labeled_set: Path) -> None:
    original = fake_labeled_set.read_bytes()
    labeled = labeled_set.load_labeled_set(fake_labeled_set)
    evaluation = labeled_set.evaluate_labeled_set(labeled)
    runner = CliRunner()
    args = ["gate", "--labeled-set", str(fake_labeled_set)]

    result = runner.invoke(polysemy, [*args, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload == evaluation.as_dict()
    assert payload["format"] == "folio-insights/polysemy-fp-gate/v1"
    assert payload["cases_sha256"] == labeled.cases_sha256()
    assert payload["gate"] == evaluation.report.as_dict()
    assert payload["gate"]["status"] == "fail"
    assert payload["gate"]["certified"] is False
    assert payload["llm_label"] == "fake:always-polysemy"
    repeat = runner.invoke(polysemy, [*args, "--json"])
    assert repeat.exit_code == 0
    assert repeat.stdout_bytes == result.stdout_bytes

    table = runner.invoke(polysemy, args)
    assert table.exit_code == 0
    assert "Polysemy FP gate" in table.stdout
    assert "Wilson 95% upper bound" in table.stdout
    assert fake_labeled_set.read_bytes() == original


def test_empty_labeled_set_has_no_breakdown_rows() -> None:
    labeled = labeled_set.LabeledSet(format=labeled_set.LABELED_SET_FORMAT, cases=())
    payload = labeled_set.evaluate_labeled_set(labeled).as_dict()

    assert payload["breakdown"] == []
    assert payload["totals"] == {"samples": 0, "false_positives": 0, "false_negatives": 0}
    assert payload["gate"]["status"] == "fail"
