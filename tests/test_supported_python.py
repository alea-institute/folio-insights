"""Every script and module must run on the oldest Python the project supports."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SOURCES = sorted(p for root in ("src", "api", "scripts") for p in (REPO / root).rglob("*.py"))


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(REPO)))
def test_source_parses(path: Path) -> None:
    """A Python 3.11 run refuses syntax that only a later version reads."""
    ast.parse(path.read_text(encoding="utf-8"), filename=path.name)


@pytest.mark.parametrize("hashes", [["aa"], ["aa", "bb", "cc"]])
def test_lock_block_continues_every_line_but_the_last_hash(hashes: list[str]) -> None:
    path = REPO / "scripts" / "pin_folio_resolve_lock.py"
    spec = importlib.util.spec_from_file_location("pin_folio_resolve_lock", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    block = "".join(module.render_block("some-package", "1.2.3", hashes, "the-parent"))
    pinned = " ".join(f"--hash=sha256:{h}" for h in hashes)
    requirement, comment = block.replace(" \\\n", "\n").rstrip("\n").rsplit("\n", 1)
    assert " ".join(requirement.split()) == f"some-package==1.2.3 {pinned}"
    assert comment == "    # via the-parent"
    assert block.count("\\\n") == len(hashes)  # the package line, and all hashes but the last
