"""DispositionRecord canonical schema + append-only JSONL + read_dispositions tests (D-3, B3/B4/B6/B7)."""
import fcntl
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from typing import TextIO

import pytest

from folio_insights.polysemy import (
    DispositionRecord,
    ProposedFork,
    append_disposition,
    read_dispositions,
)

pytestmark = pytest.mark.polysemy_spike


def _sample_record(decision: str = "accept") -> DispositionRecord:
    return DispositionRecord(
        cluster_id="fi:PrototypeCluster_a3f81c4e",
        term="consideration",
        proposed_fork=ProposedFork(
            cluster_id="fi:PrototypeCluster_a3f81c4e",
            term="consideration",
            frameworks=["CommonLaw", "Restatement", "FRE"],
            uses_analogousTo=True,
            prime_analogate="fi:Consideration_CommonLaw",
            proportional_relation="common-law bargain::civil-law cause",
            distinction_kind="analogica",
            suggested_child_iris=[
                "fi:Consideration_CommonLaw",
                "fi:Consideration_Restatement",
            ],
        ),
        decision=decision,
        rationale="Reviewed via fixture seed",
        reviewer_did="did:key:z6MkpzW3hVDsLMxk8Hq9j8g4FqTVQxN3Ycr2PRSbNb7GwLmP",
        reviewed_at_iso="2026-04-23T12:00:00+00:00",
        detector_verdict={
            "kind": "rule",
            "decision": "polysemy",
            "rule_confidence": 0.72,
            "matched_rules": ["R1-R2-R3-pass"],
            "evidence_score": 0.81,
        },
    )


def test_jsonl_schema_matches_phase15_contract() -> None:
    rec = _sample_record()
    payload = rec.model_dump_json()
    parsed = json.loads(payload)
    # Canonical (revision 1) fields — no detector_confidence float (B6):
    assert parsed["schema_version"] == "1"
    assert set(parsed.keys()) >= {
        "schema_version",
        "cluster_id",
        "term",
        "proposed_fork",
        "decision",
        "rationale",
        "reviewer_did",
        "reviewed_at_iso",
        "detector_verdict",
        "signature",
        "audit_label",
        "audit_agreement",
    }
    # detector_confidence must NOT exist in the canonical schema (B6 regression guard)
    assert "detector_confidence" not in parsed
    assert isinstance(parsed["detector_verdict"], dict)
    # ProposedFork.uses_analogousTo is present (B7)
    assert parsed["proposed_fork"]["uses_analogousTo"] is True
    # Literal enforcement:
    with pytest.raises(Exception):
        DispositionRecord.model_validate_json(
            payload.replace('"accept"', '"maybe"')
        )


def test_append_only(tmp_path: Path) -> None:
    log = tmp_path / "dispositions.jsonl"
    append_disposition(_sample_record("accept"), path=log)
    append_disposition(_sample_record("reject"), path=log)
    append_disposition(_sample_record("modify"), path=log)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    decisions = [json.loads(line)["decision"] for line in lines]
    assert decisions == ["accept", "reject", "modify"]
    assert json.loads(lines[0])["decision"] == "accept"


def test_read_dispositions_yields_records(tmp_path: Path) -> None:
    """B4 — read_dispositions() consumed by 01-06 FP audit."""
    log = tmp_path / "dispositions.jsonl"
    append_disposition(_sample_record("accept"), path=log)
    append_disposition(_sample_record("reject"), path=log)
    # Embed a blank line (should be skipped):
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n")
    append_disposition(_sample_record("modify"), path=log)

    records = list(read_dispositions(log))
    assert len(records) == 3
    assert [r.decision for r in records] == ["accept", "reject", "modify"]
    assert all(isinstance(r, DispositionRecord) for r in records)
    # Round-trip detector_verdict preservation (no lossy float coercion)
    assert records[0].detector_verdict["evidence_score"] == 0.81


@pytest.mark.parametrize(
    "ending", [b"", b"\xc3", b"\n\n"], ids=["partial-json", "partial-utf8", "trailing-blank"]
)
def test_append_refuses_torn_tail(tmp_path: Path, ending: bytes) -> None:
    log = tmp_path / "dispositions.jsonl"
    complete = _sample_record().model_dump_json().encode("utf-8")
    torn = b'{"reviewer_did":"synthetic-reviewer","rationale":"synthetic-record' + ending
    original = complete + b"\n\n" + torn
    log.write_bytes(original)

    with pytest.raises(ValueError, match=r"\bline 3\b") as error:
        append_disposition(_sample_record("modify"), log)

    assert "synthetic-reviewer" not in str(error.value)
    assert "synthetic-record" not in str(error.value)
    assert log.read_bytes() == original


def test_append_after_complete_record_without_newline(tmp_path: Path) -> None:
    log = tmp_path / "dispositions.jsonl"
    original, new = _sample_record(), _sample_record("modify")
    original_bytes = original.model_dump_json().encode("utf-8")
    log.write_bytes(original_bytes)

    append_disposition(new, log)

    assert log.read_bytes().startswith(original_bytes + b"\n")
    assert list(read_dispositions(log)) == [original, new]


def test_concurrent_writers_append_distinct_records(tmp_path: Path) -> None:
    log = tmp_path / "dispositions.jsonl"
    original = _sample_record()
    log.write_text(original.model_dump_json(), encoding="utf-8")
    writer_count = 8
    ready = Barrier(writer_count, timeout=5)

    def append(index: int) -> None:
        record = _sample_record("modify").model_copy(update={"cluster_id": f"c-{index}"})
        ready.wait()
        append_disposition(record, log)

    with ThreadPoolExecutor(max_workers=writer_count) as executor:
        list(executor.map(append, range(writer_count)))

    first, *added = read_dispositions(log)
    assert first == original
    assert len(added) == writer_count
    assert {record.cluster_id for record in added} == {f"c-{i}" for i in range(writer_count)}
    assert len(log.read_bytes().splitlines()) == writer_count + 1


def test_waiting_writer_validates_tail_after_acquiring_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "dispositions.jsonl"
    original = _sample_record().model_dump_json() + "\n"
    log.write_text(original, encoding="utf-8")
    torn = '{"rationale":"interrupted'
    waiting = Event()
    flock = fcntl.flock

    def signal_attempt(file: TextIO, operation: int) -> None:
        waiting.set()
        flock(file, operation)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with log.open("a", encoding="utf-8") as predecessor:
            flock(predecessor, fcntl.LOCK_EX)
            monkeypatch.setattr(fcntl, "flock", signal_attempt)
            pending = executor.submit(append_disposition, _sample_record("modify"), log)
            assert waiting.wait(timeout=5)
            predecessor.write(torn)

        with pytest.raises(ValueError, match=r"\bline 2\b"):
            pending.result(timeout=5)

    assert log.read_text(encoding="utf-8") == original + torn


def test_append_preserves_clean_legacy_log(tmp_path: Path) -> None:
    log = tmp_path / "dispositions.jsonl"
    legacy = _sample_record("reject").model_dump(exclude={"labeler"})
    legacy["rationale"] = ""
    original = (json.dumps(legacy) + "\r\n\r\n").encode("utf-8")
    log.write_bytes(original)

    new = _sample_record("modify")
    append_disposition(new, log)

    assert log.read_bytes().startswith(original)
    assert list(read_dispositions(log)) == [DispositionRecord.model_validate(legacy), new]
