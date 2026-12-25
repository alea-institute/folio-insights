"""The server images install PyTorch's CPU build, and the build stops if CUDA returns."""
from __future__ import annotations

import importlib.util
import re
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _script("check_cpu_torch")
export = _script("export_image_locks")


def _install(site: Path, name: str, version: str) -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")


@pytest.fixture()
def cpu_site(tmp_path: Path) -> Path:
    """A CPU-only environment, with the torch.cuda module and libraries every build has."""
    _install(tmp_path, "torch", "2.11.0+cpu")
    _install(tmp_path, "numpy", "2.0.0")
    for name in ("torch/cuda/__init__.py", "torch/lib/libtorch_cpu.so", "torch/lib/libc10.so",
                 "torch/lib/libtorch_python.so", "torch/lib/libgomp.so.1"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return tmp_path


def test_cpu_environment_passes(cpu_site: Path) -> None:
    assert check.problems([cpu_site]) == []


@pytest.mark.parametrize("name", ["nvidia-cublas", "cuda-toolkit", "cuda-bindings", "triton"])
def test_gpu_package_is_refused(cpu_site: Path, name: str) -> None:
    _install(cpu_site, name, "1.0")
    assert check.problems([cpu_site]) == [f"GPU package installed: {name} 1.0"]


@pytest.mark.parametrize("name", [
    "torch/lib/libtorch_cuda.so", "torch/lib/libc10_cuda.so", "nvidia/cublas/libcublas.so.13",
    "nvidia/nccl/libnccl.so.2", "other/libcudnn_ops_train_cpu.so.9",
])
def test_gpu_library_is_refused(cpu_site: Path, name: str) -> None:
    path = cpu_site / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    assert check.problems([cpu_site]) == [f"GPU library present: {name}"]


@pytest.mark.parametrize("version", ["2.11.0", "2.11.0+cu130"])
def test_other_torch_builds_are_refused(tmp_path: Path, version: str) -> None:
    _install(tmp_path, "torch", version)
    assert check.problems([tmp_path]) == [f"torch {version} is not a CPU build"]


def test_missing_torch_is_refused(tmp_path: Path) -> None:
    assert check.problems([tmp_path]) == ["torch is not installed"]


def test_image_lock_leaves_out_torch_and_every_cuda_package() -> None:
    text = (REPO_ROOT / "requirements.lock").read_text(encoding="utf-8")
    names = re.findall(r"^([A-Za-z0-9][\w.-]*)==", text, re.M)
    assert "sentence-transformers" in names  # torch's user is still installed
    assert [n for n in names if n == "torch" or check.GPU_PACKAGE.match(n)] == []


def test_every_linux_only_need_of_the_pypi_torch_is_dropped() -> None:
    """A CUDA dependency under a new name must not slip into the image lock unseen."""
    packages = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    torch = next(p for p in packages if p["name"] == "torch")
    linux_only = {d["name"] for d in torch["dependencies"] if "linux" in d.get("marker", "")}
    _, replaced = export.torch_packages(REPO_ROOT / "uv.lock")
    assert linux_only and linux_only <= set(replaced)


def test_local_locks_keep_the_pypi_torch() -> None:
    dev = (REPO_ROOT / "requirements.dev.lock").read_text(encoding="utf-8")
    assert re.search(r"^torch==[\d.]+ ", dev, re.M) and "nvidia-cublas==" in dev
    for name in ("uv.lock", "pyproject.toml"):
        assert "download.pytorch.org" not in (REPO_ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(("text", "current"), [
    (f"torch==2.11.0+cpu \\\n    --hash=sha256:{'a' * 64}\n", True),
    ("torch==2.11.0+cpu\n", False),
    (f"torch==2.10.0+cpu \\\n    --hash=sha256:{'a' * 64}\n", False),
    (f"torch==2.11.0 \\\n    --hash=sha256:{'a' * 64}\n", False),
], ids=["current", "no-hash", "old-version", "cuda-build"])
def test_torch_lock_must_match_uv_lock_and_carry_hashes(text: str, current: bool) -> None:
    assert export.torch_cpu_lock_is_current(text, "2.11.0") is current


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "Dockerfile.web"])
def test_cpu_torch_goes_in_first_and_the_check_runs_last(dockerfile: str) -> None:
    text = (REPO_ROOT / dockerfile).read_text(encoding="utf-8")
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    installs = [m.start() for m in re.finditer(r"uv pip install", text)]
    torch = text.index("-r requirements.torch-cpu.lock")
    assert installs[0] < torch < installs[1]
    assert export.TORCH_CPU_INDEX in text[installs[0]:torch]
    assert text.index("python scripts/check_cpu_torch.py") > installs[-1]


def test_worker_image_installs_no_torch() -> None:
    lock = (REPO_ROOT / "requirements.worker.lock").read_text(encoding="utf-8")
    names = re.findall(r"^([A-Za-z0-9][\w.-]*)==", lock, re.M)
    assert names and [n for n in names if n == "torch" or check.GPU_PACKAGE.match(n)] == []
