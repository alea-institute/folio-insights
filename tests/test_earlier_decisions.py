"""A unit whose source text changed shows the decision made on its earlier wording."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import main
from folio_insights.services import earlier_decisions as module
from folio_insights.services.earlier_decisions import (
    decisions_on_gone_units,
    earlier_decisions,
)

OLD = "Ask only leading questions on cross-examination of a hostile witness."
NEW = "Ask only short leading questions on cross-examination of a hostile witness."
OTHER = "File every motion in limine before the pretrial conference."


def unit(unit_id: str, text: str) -> dict:
    return {"id": unit_id, "text": text, "unit_type": "advice", "source_file": "a.md",
            "source_section": ["Cross"], "folio_tags": [], "confidence": 0.9}


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    main.configure(output_dir=tmp_path)
    source(tmp_path, unit("old", OLD), unit("other", OTHER))
    return TestClient(main.app)


def source(tmp_path: Path, *units: dict) -> None:
    (tmp_path / "c").mkdir(exist_ok=True)
    path = tmp_path / "c" / "extraction.json"
    path.write_text(json.dumps({"units": list(units)}), encoding="utf-8")


def decide(client: TestClient, unit_id: str, status: str, **more: str) -> dict:
    answer = client.post(f"/api/v1/units/{unit_id}/review?corpus=c", json={"status": status, **more})
    assert answer.status_code == 200
    return answer.json()


def units(client: TestClient) -> dict[str, dict]:
    return {u["id"]: u for u in client.get("/api/v1/units?corpus=c").json()}


@pytest.mark.parametrize("status", ["approved", "rejected", "edited"])
def test_a_changed_unit_shows_the_earlier_decision_and_stays_undecided(
    client: TestClient, tmp_path: Path, status: str
) -> None:
    edit = "Lead on cross." if status == "edited" else None
    decide(client, "old", status, note="Why.", **({"edited_text": edit} if edit else {}))
    assert units(client)["old"]["earlier_decision"] is None

    source(tmp_path, unit("new", NEW), unit("other", OTHER))
    shown = units(client)
    assert shown["new"]["review_status"] == "unreviewed"
    assert shown["new"]["edited_text"] is None
    earlier = shown["new"]["earlier_decision"]
    assert earlier.pop("reviewed_at")
    assert earlier == {"text": OLD, "status": status, "edited_text": edit, "note": "Why."}
    assert shown["other"]["earlier_decision"] is None

    # The gone unit's decision is no progress on this corpus
    stats = client.get("/api/v1/review/stats?corpus=c").json()
    assert (stats["total"], stats["unreviewed"], stats[status]) == (2, 2, 0)

    decide(client, "new", "approved")
    assert units(client)["new"]["earlier_decision"] is None


def test_a_source_that_takes_up_the_edit_shows_the_edit(client: TestClient, tmp_path: Path) -> None:
    edit = "Confine every cross to facts the witness already gave in deposition."
    decide(client, "old", "edited", edited_text=edit)
    source(tmp_path, unit("new", edit))
    assert units(client)["new"]["earlier_decision"]["edited_text"] == edit


async def test_a_tasks_units_show_it_too(client: TestClient, tmp_path: Path) -> None:
    decide(client, "old", "rejected")
    source(tmp_path, unit("new", NEW))
    db = await main.get_db_for_corpus("c", writable=True)
    try:
        await db.execute("INSERT INTO task_unit_links (task_id, unit_id, corpus_name) "
                         "VALUES ('t', 'new', 'c')")
        await db.commit()
    finally:
        await db.close()
    [shown] = client.get("/api/v1/corpus/c/tasks/t/units").json()
    assert shown["earlier_decision"]["status"] == "rejected"


def test_a_unit_unlike_any_earlier_text_shows_nothing() -> None:
    gone = [{"unit_id": "old", "status": "approved", "original_text": OLD, "edited_text": None,
             "reviewer_note": "", "reviewed_at": None}]
    assert earlier_decisions([unit("x", OTHER), unit("y", "")], gone) == {}
    assert decisions_on_gone_units([unit("old", OLD)], gone) == []


def test_the_closest_earlier_text_wins() -> None:
    gone = [{"unit_id": i, "status": s, "original_text": t, "edited_text": None,
             "reviewer_note": "", "reviewed_at": None}
            for i, s, t in (("a", "rejected", OLD), ("b", "approved", NEW + " Always."))]
    assert earlier_decisions([unit("x", NEW)], gone)["x"]["status"] == "approved"


def test_the_comparisons_grow_with_the_corpus_and_not_its_square(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compared: list[int] = []

    class Counted(module.SequenceMatcher):
        def ratio(self) -> float:
            compared.append(1)
            return super().ratio()

    monkeypatch.setattr(module, "SequenceMatcher", Counted)
    many = [unit(f"n{n}", f"The witness said number {n} was new.") for n in range(300)]
    gone = [{"unit_id": f"g{n}", "status": "approved", "edited_text": None, "reviewer_note": "",
             "original_text": f"The witness said number {n} was old.", "reviewed_at": None}
            for n in range(300)]
    found = earlier_decisions(many, gone)
    assert len(compared) <= 5 * len(many)
    assert all(f" {n} " in found[f"n{n}"]["text"] for n in range(300))
