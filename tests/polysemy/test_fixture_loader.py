"""Fixture loader tests — OQ-3 gate (FRE distinct from Restatement) + TTL emission smoke."""
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.polysemy_spike

FIXTURE_DIR = Path(".planning/phases/01-polysemy-distinguo-spike/fixtures/consideration")


def _write_shard(path: Path, iri: str, source_doc: str) -> None:
    path.write_text(
        json.dumps({
            "iri": iri,
            "framework": "CommonLaw",
            "source_doc": source_doc,
            "extracted_text": "Synthetic consideration excerpt.",
            "axiom_summary": "A promise is exchanged for performance.",
        }),
        encoding="utf-8",
    )


def test_rejects_duplicate_shard_iri_with_both_filenames(tmp_path: Path) -> None:
    from folio_insights.polysemy.fixture_loader import load_consideration_fixtures

    iri = "urn:example:shard:duplicate"
    _write_shard(tmp_path / "first.json", iri, "Synthetic opinion A")
    _write_shard(tmp_path / "second.json", iri, "Synthetic opinion B")

    with pytest.raises(ValueError) as exc_info:
        load_consideration_fixtures(tmp_path)

    message = str(exc_info.value)
    assert iri in message
    assert "first.json" in message
    assert "second.json" in message


def test_unique_shards_load_in_filename_order(tmp_path: Path) -> None:
    from folio_insights.polysemy.fixture_loader import load_consideration_fixtures

    first_iri = "urn:example:shard:z"
    last_iri = "urn:example:shard:a"
    _write_shard(tmp_path / "z-last.json", last_iri, "Synthetic opinion Z")
    _write_shard(tmp_path / "a-first.json", first_iri, "Synthetic opinion A")

    assert [shard.iri for shard in load_consideration_fixtures(tmp_path)] == [
        first_iri,
        last_iri,
    ]


def test_at_least_20_shards_across_3_frameworks() -> None:
    from folio_insights.polysemy.fixture_loader import load_consideration_fixtures

    shards = load_consideration_fixtures(FIXTURE_DIR)
    assert len(shards) >= 20, f"CONTEXT.md D-1 floor: ≥20 shards, got {len(shards)}"
    frameworks = {s.framework for s in shards}
    assert len(frameworks) >= 3, f"D-1: ≥3 frameworks, got {frameworks}"
    for fw in ("CommonLaw", "Restatement"):
        count = sum(1 for s in shards if s.framework == fw)
        assert count >= 3, f"N≥3 per framework (PITFALLS L651): {fw} has {count}"


def test_fre_axioms_distinct_from_restatement() -> None:
    """OQ-3 gate: FRE axioms MUST encode judicial-weighing semantics, not bargain.

    If this fails, swap in UCC §2-209 shards per A9 backup.
    """
    from folio_insights.polysemy.fixture_loader import load_consideration_fixtures

    shards = load_consideration_fixtures(FIXTURE_DIR)
    fre_axioms = " ".join(
        s.axiom_summary.lower() for s in shards if s.framework == "FRE"
    )
    if not fre_axioms:
        pytest.skip("No FRE shards — UCC backup path active (A9)")
    # FRE axioms should mention weighing/relevance/probative terminology
    has_weighing_language = any(
        term in fre_axioms
        for term in ("weigh", "relevance", "probative", "prejudic", "judicial")
    )
    assert has_weighing_language, (
        "OQ-3 gate: FRE axioms do not encode judicial-weighing semantics; "
        "fixture drift or Restatement-overlap detected. Swap to UCC §2-209 per A9."
    )
    # And should NOT be dominated by bargain/exchange semantics
    bargain_hits = sum(
        1 for term in ("bargained", "exchange", "promise") if term in fre_axioms
    )
    assert bargain_hits <= 1, (
        "OQ-3 gate: FRE axioms overlap Restatement's bargain vocabulary — "
        "consider re-phrasing or swapping to UCC."
    )


def test_ttl_emission_contains_vocab() -> None:
    from folio_insights.polysemy.fixture_loader import (
        consideration_fixtures_to_ttl,
        load_consideration_fixtures,
    )

    ttl = consideration_fixtures_to_ttl(load_consideration_fixtures(FIXTURE_DIR))
    assert "@prefix fi:" in ttl
    assert "fi:axiomSummary" in ttl
    assert "fi:inFramework" in ttl
