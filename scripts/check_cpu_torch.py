#!/usr/bin/env python3
"""Fail when a server image carries GPU packages.

The server has no GPU, and PyTorch's default Linux wheel brings several gigabytes of
NVIDIA CUDA libraries. The Docker builds install PyTorch's CPU build instead, then run
this check with the finished environment's Python, so a dependency change that brings
the GPU packages back stops the build.

Standard library only: it runs in the image build, before anything else is known to work.
"""

from __future__ import annotations

import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

# Triton is the GPU compiler that only CUDA builds of PyTorch depend on.
GPU_PACKAGE = re.compile(r"^(nvidia|cuda|cupy|triton)([-_.]|$)", re.IGNORECASE)
# Shared libraries, wherever they sit: a CUDA build of torch bundles its own.
GPU_LIBRARY = re.compile(
    r"^lib(torch_cuda|c10_cuda|caffe2_nvrtc|cuda|cudnn|cublas|cufft|cufile|cupti|curand"
    r"|cusolver|cusparse|nccl|nvrtc|nvjitlink|nvshmem|nvtoolsext)[^/]*\.so(\.|$)",
    re.IGNORECASE,
)
CPU_BUILD = re.compile(r"\+cpu$")


def problems(site_packages: list[Path]) -> list[str]:
    """Every reason these package folders are not a CPU-only environment."""
    found: list[str] = []
    paths = [str(path) for path in site_packages]
    versions: dict[str, str] = {}
    for dist in metadata.distributions(path=paths):
        name = dist.metadata["Name"] or ""
        versions[name.lower()] = dist.version
        if GPU_PACKAGE.match(name):
            found.append(f"GPU package installed: {name} {dist.version}")
    for root in site_packages:
        found.extend(
            f"GPU library present: {path.relative_to(root)}"
            for path in root.rglob("*.so*") if GPU_LIBRARY.match(path.name)
        )
    torch = versions.get("torch")
    if torch is None:
        found.append("torch is not installed")
    elif not CPU_BUILD.search(torch):
        found.append(f"torch {torch} is not a CPU build")
    return sorted(found)


def main() -> int:
    roots = [Path(p) for p in sys.path if Path(p).name == "site-packages"]
    if found := problems(roots):
        print("error: this image must not carry GPU packages", *found, sep="\n  ", file=sys.stderr)
        return 1
    # The files look right; now prove that torch loads without the GPU libraries.
    code = "import torch; assert torch.version.cuda is None; torch.ones(2, 2) @ torch.ones(2, 2)"
    if subprocess.run([sys.executable, "-B", "-c", code], check=False).returncode != 0:
        print("error: torch does not load as a CPU build", file=sys.stderr)
        return 1
    print("CPU-only torch; no GPU packages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
