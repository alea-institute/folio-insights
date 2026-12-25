"""Tests for task-specific review endpoints: bulk approve, CRUD, hierarchy edits, source authority."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from api import main as api_main
from api.db.models import SCHEMA_SQL
from api.main import app
from api.routes import discovery as discovery_mod


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def configure_tmp_output(tmp_path: Path):
    """Point the API at a temporary directory for each test."""
    api_main.configure(output_dir=tmp_path)
    discovery_mod.reset_discovery_job_manager()
    yield tmp_path


@pytest.fixture()
async def client():
    """Async HTTPX test client."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _create_corpus(client: AsyncClient, name: str = "Test Corpus") -> str:
    """Helper to create a corpus and return its id."""
    resp = await client.post("/api/v1/corpora", json={"name": name})
    assert resp.status_code == 201
    return resp.json()["id"]


async def _setup_seeded_corpus(
    tmp_path: Path, client: AsyncClient
) -> str:
    """Create corpus with extraction output and seed tasks."""
    corpus_id = await _create_corpus(client, name="review-test")
    corpus_dir = tmp_path / corpus_id

    extraction = {
        "corpus": corpus_id,
        "total_units": 3,
        "units": [
            {
                "id": f"unit-{i:03d}",
                "text": f"Unit text {i}",
                "unit_type": "advice",
                "source_file": "source.md",
                "confidence": 0.9 - i * 0.1,
                "folio_tags": [],
                "original_span": {"start": 0, "end": 10, "source_file": "source.md"},
                "source_section": [],
                "surprise_score": 0.5,
                "content_hash": f"hash{i}",
                "lineage": [],
                "cross_references": [],
            }
            for i in range(1, 4)
        ],
    }
    (corpus_dir / "extraction.json").write_text(json.dumps(extraction))

    api_main._extraction_data.clear()
    api_main.load_extraction(corpus_id)

    # Write task_tree.json for bulk approve by confidence
    tree_data = [
        {"id": "task-a", "label": "Task A", "confidence": 0.95},
        {"id": "task-b", "label": "Task B", "confidence": 0.5},
        {"id": "task-c", "label": "Task C", "confidence": 0.3},
    ]
    (corpus_dir / "task_tree.json").write_text(json.dumps(tree_data))

    import aiosqlite

    db_path = corpus_dir / "review.db"
    async with aiosqlite.connect(str(db_path)) as db:
        await db.executescript(SCHEMA_SQL)
        for t in [
            ("task-a", "Task A", None),
            ("task-b", "Task B", "task-a"),
            ("task-c", "Task C", "task-a"),
        ]:
            await db.execute(
                "INSERT INTO task_decisions (task_id, corpus_name, label, parent_task_id, status) "
                "VALUES (?, ?, ?, ?, 'unreviewed')",
                (t[0], corpus_id, t[1], t[2]),
            )
        # Link units
        await db.execute(
            "INSERT INTO task_unit_links (task_id, unit_id, corpus_name) "
            "VALUES ('task-a', 'unit-001', ?)",
            (corpus_id,),
        )
        await db.execute(
            "INSERT INTO task_unit_links (task_id, unit_id, corpus_name) "
            "VALUES ('task-b', 'unit-002', ?)",
            (corpus_id,),
        )
        await db.commit()

    return corpus_id


# ---------------------------------------------------------------------------
# Tests: Bulk approve
# ---------------------------------------------------------------------------


async def test_task_bulk_approve(
    client: AsyncClient, configure_tmp_output: Path
):
    """POST /corpus/{id}/tasks/bulk-approve with task_ids approves specified tasks."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/tasks/bulk-approve",
        json={"task_ids": ["task-a", "task-b"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["approved_count"] == 2
    assert set(data["task_ids"]) == {"task-a", "task-b"}

    # Verify via single task endpoint
    task_resp = await client.get(f"/api/v1/corpus/{corpus_id}/tasks/task-a")
    assert task_resp.json()["review_status"] == "approved"


# ---------------------------------------------------------------------------
# Tests: Task CRUD
# ---------------------------------------------------------------------------


async def test_task_create_manual(
    client: AsyncClient, configure_tmp_output: Path
):
    """POST /corpus/{id}/tasks creates a manual task."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)

    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/tasks",
        json={"label": "New Manual Task", "parent_task_id": "task-a"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["label"] == "New Manual Task"
    assert data["is_manual"] is True
    assert data["parent_task_id"] == "task-a"


async def test_task_delete(
    client: AsyncClient, configure_tmp_output: Path
):
    """DELETE /corpus/{id}/tasks/{task_id} removes a task and orphans its units."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)

    # Verify task-b exists with a unit
    units_resp = await client.get(f"/api/v1/corpus/{corpus_id}/tasks/task-b/units")
    assert len(units_resp.json()) == 1

    # Delete task-b
    resp = await client.delete(f"/api/v1/corpus/{corpus_id}/tasks/task-b")
    assert resp.status_code == 204

    # Verify task-b no longer exists
    get_resp = await client.get(f"/api/v1/corpus/{corpus_id}/tasks/task-b")
    assert get_resp.status_code == 404


# ---------------------------------------------------------------------------
# Tests: Hierarchy edits
# ---------------------------------------------------------------------------


async def test_hierarchy_edit_move(
    client: AsyncClient, configure_tmp_output: Path
):
    """POST /corpus/{id}/tasks/hierarchy-edit with move updates parent."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)

    # Move task-c to be child of task-b instead of task-a
    resp = await client.post(
        f"/api/v1/corpus/{corpus_id}/tasks/hierarchy-edit",
        json={
            "edit_type": "move",
            "source_task_id": "task-c",
            "target_task_id": "task-b",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["edit_type"] == "move"

    # Verify parent changed
    task_resp = await client.get(f"/api/v1/corpus/{corpus_id}/tasks/task-c")
    assert task_resp.json()["parent_task_id"] == "task-b"


# ---------------------------------------------------------------------------
# Tests: structure edits that would lose tasks or units
# ---------------------------------------------------------------------------


def _shape(nodes: list[dict]) -> dict:
    return {n["id"]: (n["unit_count"], _shape(n["children"])) for n in nodes}


async def _tree(client: AsyncClient, corpus_id: str) -> dict:
    return _shape((await client.get(f"/api/v1/corpus/{corpus_id}/tasks/tree")).json())


async def _edit(client: AsyncClient, corpus_id: str, kind: str, source: str, target: str):
    return await client.post(
        f"/api/v1/corpus/{corpus_id}/tasks/hierarchy-edit",
        json={"edit_type": kind, "source_task_id": source, "target_task_id": target},
    )


@pytest.mark.parametrize("kind, source, target, status", [
    ("move", "task-a", "task-b", 409),  # under its own child
    ("move", "task-a", "task-a", 409),
    ("merge", "task-b", "task-b", 409),
    ("move", "task-b", "gone", 404),
    ("merge", "task-b", "gone", 404),
    ("move", "gone", "task-b", 404),
])
async def test_an_edit_that_would_lose_tasks_is_refused(
    client: AsyncClient, configure_tmp_output: Path, kind: str, source: str, target: str, status: int
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    before = await _tree(client, corpus_id)
    resp = await _edit(client, corpus_id, kind, source, target)
    assert resp.status_code == status, resp.text
    assert await _tree(client, corpus_id) == before
    import sqlite3

    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        assert db.execute("SELECT COUNT(*) FROM hierarchy_edits").fetchone() == (0,)


async def test_merging_a_parent_keeps_its_children_and_contradictions(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    import sqlite3

    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        db.execute("INSERT INTO contradictions (task_id, unit_id_a, unit_id_b, nli_score, "
                   "contradiction_type, corpus_name) VALUES ('task-a','unit-001','unit-002',0.9,'full',?)",
                   (corpus_id,))
    # Into its own child: the child takes the parent's place.
    assert (await _edit(client, corpus_id, "merge", "task-a", "task-b")).status_code == 200
    assert await _tree(client, corpus_id) == {"task-b": (2, {"task-c": (0, {})})}
    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        assert db.execute("SELECT task_id FROM contradictions").fetchall() == [("task-b",)]
        assert db.execute("SELECT parent_task_id FROM task_decisions WHERE task_id='task-b'").fetchone() == (None,)


@pytest.mark.parametrize("source, target, kept", [
    (None, None, None),
    ("keep_a", None, "keep_a"),  # the reviewer's answer survives the merge
    (None, "keep_b", "keep_b"),
    ("keep_a", "keep_b", "keep_b"),
])
async def test_merging_two_tasks_with_the_same_contradiction_keeps_one(
    client: AsyncClient, configure_tmp_output: Path,
    source: str | None, target: str | None, kept: str | None,
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    import sqlite3

    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        db.executemany(
            "INSERT INTO contradictions (task_id, unit_id_a, unit_id_b, nli_score, "
            "contradiction_type, corpus_name, resolution) VALUES (?, 'unit-001', ?, 0.9, 'full', ?, ?)",
            [("task-b", "unit-002", corpus_id, source), ("task-a", "unit-002", corpus_id, target),
             ("task-b", "unit-003", corpus_id, None)])
    assert (await _edit(client, corpus_id, "merge", "task-b", "task-a")).status_code == 200
    with sqlite3.connect(configure_tmp_output / corpus_id / "review.db") as db:
        assert db.execute("SELECT task_id, unit_id_b, resolution FROM contradictions "
                          "ORDER BY unit_id_b").fetchall() == [
            ("task-a", "unit-002", kept), ("task-a", "unit-003", None)]


async def test_deleting_a_task_moves_its_children_up(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    await _edit(client, corpus_id, "move", "task-c", "task-b")  # a > b > c
    assert (await client.delete(f"/api/v1/corpus/{corpus_id}/tasks/task-b")).status_code == 204
    assert await _tree(client, corpus_id) == {"task-a": (1, {"task-c": (0, {})})}


# ---------------------------------------------------------------------------
# Tests: Source authority
# ---------------------------------------------------------------------------


async def test_source_authority_upsert(
    client: AsyncClient, configure_tmp_output: Path
):
    """PUT /corpus/{id}/source-authority creates and updates authority."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)

    # Create
    resp = await client.put(
        f"/api/v1/corpus/{corpus_id}/source-authority",
        json={"source_file": "mauet.md", "authority_level": 9, "author": "Mauet"},
    )
    assert resp.status_code == 200
    assert resp.json()["authority_level"] == 9

    # List
    list_resp = await client.get(f"/api/v1/corpus/{corpus_id}/source-authority")
    assert list_resp.status_code == 200
    sources = list_resp.json()
    assert len(sources) == 1
    assert sources[0]["source_file"] == "mauet.md"

    # Update
    resp2 = await client.put(
        f"/api/v1/corpus/{corpus_id}/source-authority",
        json={"source_file": "mauet.md", "authority_level": 10, "author": "Mauet"},
    )
    assert resp2.json()["authority_level"] == 10

    # Verify only one entry
    list_resp2 = await client.get(f"/api/v1/corpus/{corpus_id}/source-authority")
    assert len(list_resp2.json()) == 1


@pytest.mark.parametrize("status", ["approved", "rejected"])
async def test_a_later_decision_keeps_the_reviewers_label(
    client: AsyncClient, configure_tmp_output: Path, status: str
):
    """Approving a relabelled task approves the new label; it must not bring the old one back."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    url = f"/api/v1/corpus/{corpus_id}/tasks/task-a/review"
    for body in ({"status": "edited", "edited_label": "Better label"}, {"status": status}):
        resp = await client.post(url, json=body)
    assert (resp.json()["review_status"], resp.json()["label"]) == (status, "Better label")

    resp = await client.post(url, json={"status": "edited", "edited_label": "Best label"})
    assert resp.json()["label"] == "Best label"


async def test_approving_tasks_by_confidence_leaves_decided_ones_alone(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    base = f"/api/v1/corpus/{corpus_id}/tasks"
    await client.post(f"{base}/task-a/review", json={"status": "rejected", "note": "Too broad."})
    resp = await client.post(f"{base}/bulk-approve", json={"confidence_min": 0.4})
    assert (resp.json()["approved_count"], resp.json()["task_ids"]) == (1, ["task-b"])
    assert (await client.get(f"{base}/task-a")).json()["review_status"] == "rejected"


async def test_bulk_approve_counts_only_tasks_that_exist(
    client: AsyncClient, configure_tmp_output: Path
):
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    resp = await client.post(f"/api/v1/corpus/{corpus_id}/tasks/bulk-approve",
                             json={"task_ids": ["task-a", "unit-001"]})
    assert (resp.json()["approved_count"], resp.json()["task_ids"]) == (1, ["task-a"])


async def test_a_tasks_units_carry_their_review_decisions(
    client: AsyncClient, configure_tmp_output: Path
):
    """The Tasks page filters, colors, and approves units by this state."""
    corpus_id = await _setup_seeded_corpus(configure_tmp_output, client)
    url = f"/api/v1/corpus/{corpus_id}/tasks/task-a/units"
    (unit,) = (await client.get(url)).json()
    assert (unit["review_status"], unit["edited_text"]) == ("unreviewed", None)
    await client.post("/api/v1/units/unit-001/review", params={"corpus": corpus_id},
                      json={"status": "edited", "edited_text": "Better."})
    (unit,) = (await client.get(url)).json()
    assert (unit["review_status"], unit["edited_text"]) == ("edited", "Better.")
