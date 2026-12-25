"""Gate 5 is opt-in, and its tooling check fails when the gate is required.

``ci/build.py`` pushes images to a public registry, so nothing here may run it:
every test stubs ``subprocess.run`` (and so the build) before calling the gate.
"""
from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

import pytest

from tests.bench import test_gate5_digest as gate5


def _no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate5.shutil, "which", lambda name: None)


GATE_TESTS = [
    fn for _, fn in inspect.getmembers(gate5, inspect.isfunction)
    if any(mark.name == "gate5" for mark in getattr(fn, "pytestmark", []))
]


def test_every_gate_is_covered_here() -> None:
    assert {fn.__name__ for fn in GATE_TESTS} == {
        name for name in vars(gate5) if name.startswith("test_")
    }


@pytest.mark.parametrize("flag", [None, "", "0", "true"])
@pytest.mark.parametrize("gate", GATE_TESTS, ids=lambda fn: fn.__name__)
def test_gate_never_builds_without_the_flag(
    monkeypatch: pytest.MonkeyPatch, gate, flag: str | None  # noqa: ANN001
) -> None:
    """With every build tool present, an ordinary run still starts no process."""
    calls = _tooling_present(monkeypatch, buildx_rc=0)
    _set_flag(monkeypatch, flag)
    with pytest.raises(pytest.skip.Exception, match="GATE5_REQUIRED=1"):
        gate()
    assert calls == []


@pytest.mark.parametrize("flag", [None, "0"])
def test_build_helper_refuses_without_the_flag(
    monkeypatch: pytest.MonkeyPatch, flag: str | None
) -> None:
    """The one function that can publish refuses on its own, whoever calls it."""
    calls = _tooling_present(monkeypatch, buildx_rc=0)
    _set_flag(monkeypatch, flag)
    with pytest.raises(RuntimeError, match="GATE5_REQUIRED=1"):
        gate5._dagger_build("never", which="web")
    assert calls == []


@pytest.mark.parametrize("gate", GATE_TESTS, ids=lambda fn: fn.__name__)
def test_flag_runs_the_gate_twice(monkeypatch: pytest.MonkeyPatch, gate) -> None:  # noqa: ANN001
    """Opting in reaches the (stubbed) build, so the guard has not disabled the gate."""
    calls = _tooling_present(monkeypatch, buildx_rc=0)
    _set_flag(monkeypatch, "1")
    gate()
    assert [cmd[1:3] for cmd in calls].count(["-m", "ci.build"]) == 2


@pytest.mark.parametrize("opt_in", [False, True], ids=["default", "enabled"])
def test_gate5_marker_is_opt_in_through_pytest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opt_in: bool
) -> None:
    """Any test marked gate5 is skipped at collection, wherever it lives."""
    _set_flag(monkeypatch, "1" if opt_in else None)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    probe = tmp_path / "test_gate5_probe.py"
    probe.write_text(
        "import pytest\n\n@pytest.mark.gate5\ndef test_gate5_probe():\n    pass\n\n"
        "def test_unmarked_probe():\n    pass\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-v", "-rs", "-p", "no:cacheprovider",
            "-p", "tests.conftest", "-c", "pyproject.toml", "--strict-markers", str(probe),
        ],
        cwd=Path(__file__).resolve().parents[2],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout
    assert "::test_unmarked_probe PASSED" in result.stdout, result.stdout
    assert f"::test_gate5_probe {'PASSED' if opt_in else 'SKIPPED'}" in result.stdout, result.stdout


def test_missing_docker_fails_required_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_docker(monkeypatch)
    monkeypatch.setenv("GATE5_REQUIRED", "1")
    with pytest.raises(pytest.fail.Exception, match="Gate 5 required but cannot build"):
        gate5._require_build_tooling()


def test_unreachable_daemon_is_missing_tooling(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Probe:
        returncode = 1

    monkeypatch.setattr(gate5.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(gate5.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(gate5.subprocess, "run", lambda *a, **k: _Probe())
    assert gate5._missing_build_tooling() == "docker daemon not reachable"


class _Result:
    # What a build prints; the gate reads its digests from here.
    stdout = "".join(f"{image}: x@sha256:{'0' * 64}\n" for image in ("WEB", "WORKER"))
    stderr = ""

    def __init__(self, returncode: int) -> None:
        self.returncode = returncode


def _set_flag(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    if flag is None:
        monkeypatch.delenv("GATE5_REQUIRED", raising=False)
    else:
        monkeypatch.setenv("GATE5_REQUIRED", flag)


def _tooling_present(monkeypatch: pytest.MonkeyPatch, *, buildx_rc: int) -> list[list[str]]:
    """Docker + Dagger present and the daemon reachable; buildx exits ``buildx_rc``."""
    calls: list[list[str]] = []

    def _run(cmd: list[str], *args: object, **kwargs: object) -> _Result:
        calls.append(cmd)
        return _Result(buildx_rc if cmd[:2] == ["docker", "buildx"] else 0)

    monkeypatch.setattr(gate5.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(gate5.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(gate5.subprocess, "run", _run)
    return calls


def test_missing_buildx_is_missing_tooling(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _tooling_present(monkeypatch, buildx_rc=1)
    assert gate5._missing_build_tooling() == "docker buildx plugin not available"
    assert ["docker", "buildx", "version"] in calls


def test_missing_buildx_fails_required_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    _tooling_present(monkeypatch, buildx_rc=1)
    monkeypatch.setenv("GATE5_REQUIRED", "1")
    with pytest.raises(pytest.fail.Exception, match="docker buildx plugin not available"):
        gate5._require_build_tooling()


def test_all_tooling_present(monkeypatch: pytest.MonkeyPatch) -> None:
    _tooling_present(monkeypatch, buildx_rc=0)
    assert gate5._missing_build_tooling() is None
