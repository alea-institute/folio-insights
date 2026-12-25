"""Phase 9 U2 — the FP audit reaches the LLM only through the Phase 10 port.

The plan listed ``fp_audit``'s stale provider interface (an instructor-style
``client.chat.completions.create`` that the bridge providers never exposed).
Phase 10 U1 rerouted it through ``LLMBridge.get_llm_for_task`` ->
``TaskLLM.structured_model_sync``; these tests pin that route, including the
default (no injected bridge) path. No provider is called.
"""
from __future__ import annotations

import ast
import pathlib

from click.testing import CliRunner

from folio_insights.llm.port import TaskLLM
from folio_insights.llm.schemas import PolysemyVerdict
from folio_insights.llm.templates import POLYSEMY_FP_AUDIT
from folio_insights.polysemy import fp_audit
from folio_insights.polysemy.cli import polysemy

from tests.polysemy.test_fp_rate import _sample_record, _seed_jsonl


def test_fp_audit_has_no_stale_provider_interface() -> None:
    source = pathlib.Path(fp_audit.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    attrs = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert "completions" not in attrs and "chat" not in attrs
    assert {"get_llm_for_task", "structured_model_sync"} <= attrs


def test_default_path_goes_through_the_port(tmp_path: pathlib.Path, monkeypatch) -> None:  # noqa: ANN001
    calls = []

    def fake_structured(self, prompt, schema=None, *, template=None, temperature=0.0):  # noqa: ANN001, ANN202
        calls.append((self.task, schema, template))
        return PolysemyVerdict(decision="polysemy", polysemy_vs_homonymy_reasoning="r",
                               rationale="synthetic")

    monkeypatch.setattr(TaskLLM, "structured_model_sync", fake_structured)
    path = _seed_jsonl(tmp_path, [_sample_record(cluster_id="fi:C_x", decision="accept",
                                                 rationale="ok")])
    result = fp_audit.run_llm_audit_pass(path, tmp_path / "audit.md",
                                         llm_provider="claude-haiku-4-5")
    assert result == {"total": 1, "agreements": 1, "disagreements": 0}
    assert calls == [("polysemy_fallback", PolysemyVerdict, POLYSEMY_FP_AUDIT)]


def test_injected_port_client_needs_no_route(tmp_path: pathlib.Path, monkeypatch) -> None:  # noqa: ANN001
    """An injected port-shaped fake is used as-is: no bridge, route or credential."""
    from folio_insights.services.bridge import llm_bridge

    monkeypatch.setattr(llm_bridge, "LLMBridge", None)  # any bridge use would fail

    class _Fake:
        def __init__(self) -> None:
            self.calls: list = []

        def structured_model_sync(self, prompt, schema=None, *, template=None):  # noqa: ANN001, ANN202
            self.calls.append((schema, template))
            return PolysemyVerdict(decision="coincidence", polysemy_vs_homonymy_reasoning="r",
                                   rationale="synthetic")

    fake = _Fake()
    path = _seed_jsonl(tmp_path, [_sample_record(cluster_id="fi:C_y", decision="reject",
                                                 rationale="detector miscall")])
    result = fp_audit.run_llm_audit_pass(path, tmp_path / "audit.md", llm=fake)
    assert result == {"total": 1, "agreements": 1, "disagreements": 0}
    assert fake.calls == [(PolysemyVerdict, POLYSEMY_FP_AUDIT)]


def test_an_audit_whose_calls_fail_does_not_look_clean(tmp_path: pathlib.Path, monkeypatch) -> None:  # noqa: ANN001
    """With a bad key every call fails; "0 disagreements (of 2)" would read as agreement."""
    def refuse(self, prompt, schema=None, *, template=None, temperature=0.0):  # noqa: ANN001, ANN202
        raise RuntimeError("401 invalid credentials")

    monkeypatch.setattr(TaskLLM, "structured_model_sync", refuse)
    path = _seed_jsonl(tmp_path, [_sample_record(cluster_id=f"fi:C_{i}") for i in range(2)])
    report = tmp_path / "audit.md"
    result = CliRunner().invoke(polysemy, [
        "audit", "--dispositions-path", str(path), "--emit-disagreements", "--report-path", str(report),
    ])
    assert result.exit_code == 1, result.output
    assert "2 of 2 LLM calls failed" in " ".join(result.output.split())
    assert "**Not audited (the LLM call failed):** 2" in report.read_text("utf-8")
