"""Undo puts back exactly the rows one decision changed, or nothing."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from tests.test_task_review_api import (  # noqa: F401
    _setup_seeded_corpus,
    client,
    configure_tmp_output,
)

_LOGS = {"undo_log", "decision_nonces", "sqlite_sequence", "iri_registry"}


@pytest.fixture()
async def corpus(client: AsyncClient, configure_tmp_output: Path) -> str:  # noqa: F811
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        db.executemany(
            "INSERT INTO contradictions (task_id, unit_id_a, unit_id_b, nli_score, "
            "contradiction_type, corpus_name) VALUES (?, 'unit-001', 'unit-002', 0.9, 'full', ?)",
            [("task-a", corpus_id), ("task-b", corpus_id)])
    # The first write adds the signature columns; decide once so that they are there.
    await client.post(f"/api/v1/units/unit-003/review?corpus={corpus_id}",
                      json={"status": "edited", "edited_text": "Mine.", "note": "n"})
    return corpus_id


def _everything(root: Path, corpus: str) -> dict[str, list]:
    with sqlite3.connect(root / corpus / "review.db") as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {t: db.execute(f"SELECT rowid, * FROM {t} ORDER BY rowid").fetchall()
                for t in sorted(tables - _LOGS)}


ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "a first unit decision": ("units/unit-001/review?corpus={c}", {"status": "approved"}),
    "a second unit decision": ("units/unit-003/review?corpus={c}", {"status": "rejected"}),
    "bulk approve units": ("units/bulk-approve?corpus={c}", {"unit_ids": ["unit-001", "unit-002"]}),
    "a task decision": ("corpus/{c}/tasks/task-a/review",
                        {"status": "edited", "edited_label": "New", "note": "why"}),
    "bulk approve tasks": ("corpus/{c}/tasks/bulk-approve", {"task_ids": ["task-a", "task-b"]}),
    "a new task": ("corpus/{c}/tasks", {"label": "Mine"}),
    "a move": ("corpus/{c}/tasks/hierarchy-edit",
               {"edit_type": "move", "source_task_id": "task-b", "target_task_id": "task-c"}),
    "a merge": ("corpus/{c}/tasks/hierarchy-edit",
                {"edit_type": "merge", "source_task_id": "task-b", "target_task_id": "task-a"}),
    "a merge into a child": ("corpus/{c}/tasks/hierarchy-edit",
                             {"edit_type": "merge", "source_task_id": "task-a",
                              "target_task_id": "task-b"}),
    "a resolved contradiction": ("corpus/{c}/contradictions/1/resolve", {"resolution": "prefer_a"}),
}


async def _act(client: AsyncClient, corpus: str, name: str) -> int:  # noqa: F811
    path, body = ACTIONS[name]
    answer = await client.post("/api/v1/" + path.format(c=corpus), json=body)
    assert answer.status_code in (200, 201), answer.text
    return answer.json()["undo_id"]


async def _undo(client: AsyncClient, corpus: str, undo_id: int) -> int:  # noqa: F811
    return (await client.post(f"/api/v1/corpus/{corpus}/undo/{undo_id}")).status_code


@pytest.mark.parametrize("name", ACTIONS)
async def test_undo_restores_every_row(
    client: AsyncClient, configure_tmp_output: Path, corpus: str, name: str  # noqa: F811
) -> None:
    before = _everything(configure_tmp_output, corpus)
    undo_id = await _act(client, corpus, name)
    assert _everything(configure_tmp_output, corpus) != before
    assert await _undo(client, corpus, undo_id) == 200
    assert _everything(configure_tmp_output, corpus) == before
    assert await _undo(client, corpus, undo_id) == 404  # once


async def test_undo_never_overwrites_a_later_change(
    client: AsyncClient, configure_tmp_output: Path, corpus: str  # noqa: F811
) -> None:
    first = await _act(client, corpus, "bulk approve tasks")
    second = await _act(client, corpus, "a task decision")
    after = _everything(configure_tmp_output, corpus)
    assert await _undo(client, corpus, first) == 409
    assert _everything(configure_tmp_output, corpus) == after
    # In reverse order both go
    assert [await _undo(client, corpus, i) for i in (second, first)] == [200, 200]


async def test_undo_is_the_corpuss_own_and_a_change_of_nothing_has_none(
    client: AsyncClient, corpus: str  # noqa: F811
) -> None:
    undo_id = await _act(client, corpus, "bulk approve units")
    other = (await client.post("/api/v1/corpora", json={"name": "Other"})).json()["id"]
    assert await _undo(client, other, undo_id) == 404
    nothing = await client.post(
        f"/api/v1/units/bulk-approve?corpus={corpus}", json={"confidence_min": 0.99})
    assert (nothing.json()["approved_count"], nothing.json()["undo_id"]) == (0, None)


async def test_the_log_keeps_the_newest_decisions(
    client: AsyncClient, corpus: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr("api.services.undo.KEPT", 2)
    ids = [await _act(client, corpus, n) for n in ("a first unit decision", "a task decision",
                                                   "a resolved contradiction")]
    assert [await _undo(client, corpus, i) for i in ids] == [404, 200, 200]
