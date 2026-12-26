"""A second discovery run on a reviewed corpus keeps each task's ID and each reviewer decision."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from folio_insights.config import Settings
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span
from folio_insights.models.task import (
    Contradiction,
    DiscoveredTask,
    DiscoveryJob,
    TaskCandidate,
    TaskHierarchy,
)
from folio_insights.persistence.review_db import recover_removed_labels
from folio_insights.pipeline.discovery.orchestrator import TaskDiscoveryOrchestrator
from folio_insights.pipeline.discovery.stages.base import DiscoveryStage
from folio_insights.pipeline.discovery.stages.cross_source_merging import CrossSourceMergingStage
from folio_insights.pipeline.discovery.stages.hierarchy_construction import (
    HierarchyConstructionStage,
)


class _OneDirection:
    """Every text is equally near every other, so a stray unit joins the first task."""

    def encode(self, texts: list[str], **_: object) -> np.ndarray:
        return np.ones((len(texts), 1))


@pytest.fixture(autouse=True)
def embedding_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """A working model on every machine: without one, no stray unit is assigned to a task."""
    monkeypatch.setattr("folio_insights.services.task_clustering._get_model", _OneDirection)


class _NoFolio:
    def get_concept(self, iri: str) -> None:
        return None

    def search_by_label(self, label: str) -> list:
        return []


class _Sections(DiscoveryStage):
    """One candidate per named source section, as heading analysis makes them."""

    name = "heading_analysis"

    async def execute(self, job):  # noqa: ANN001, ANN202
        found: dict[str, TaskCandidate] = {}
        for unit in job.knowledge_units:
            path = unit.source_section
            if path == [""]:
                continue
            found.setdefault(path[-1], TaskCandidate(
                label=path[-1], heading_path=path, source_signal="heading", confidence=0.9,
                source_file=unit.source_file, knowledge_unit_ids=[],
            )).knowledge_unit_ids.append(unit.id)
        job.task_candidates = list(found.values())
        return job


class _Disputes(DiscoveryStage):
    """A contradiction between the first two units of every task."""

    name = "contradiction_detection"

    async def execute(self, job):  # noqa: ANN001, ANN202
        job.contradictions = [
            Contradiction(task_id=task_id, unit_id_a=units[0], unit_id_b=units[1],
                          nli_score=0.9, contradiction_type="full")
            for task_id, units in job.task_hierarchy.task_unit_links.items() if len(units) > 1]
        return job


class Corpus:
    def __init__(self, tmp: Path, name: str = "c") -> None:
        self.tmp, self.name, self.dir = tmp, name, tmp / name
        self.dir.mkdir(parents=True)

    def extract(self, **sections: str) -> None:
        """``Motions="u1 u2"`` puts two units under the heading "Motions"."""
        units = [
            KnowledgeUnit(id=uid, text=uid, original_span=Span(start=0, end=1, source_file="f"),
                          unit_type=KnowledgeType.ADVICE, source_file="f",
                          source_section=label.split("__")).model_dump(mode="json")
            for label, ids in sections.items() for uid in ids.split()]
        (self.dir / "extraction.json").write_text(json.dumps({"units": units}), encoding="utf-8")

    async def discover(self):  # noqa: ANN201
        hierarchy = HierarchyConstructionStage(folio_service=_NoFolio())
        hierarchy._get_llm = lambda: None  # type: ignore[method-assign]
        return await TaskDiscoveryOrchestrator(
            Settings(_env_file=None, output_dir=self.tmp), db_path=self.dir / "review.db",
            stages=[_Sections(), hierarchy, _Disputes()],
        ).run(self.name, resume=False)

    def sql(self, query: str, *args: object) -> list[tuple]:
        with sqlite3.connect(self.dir / "review.db") as conn:
            return conn.execute(query, args).fetchall()

    def ids(self) -> dict[str, str]:
        return dict(self.sql("SELECT label, task_id FROM task_decisions"))

    def decide(self, label: str, status: str, edited: str | None = None) -> None:
        self.sql("UPDATE task_decisions SET status = ?, edited_label = ? WHERE label = ?",
                 status, edited, label)

    def edit(self, kind: str, source: str, target: str | None, detail: str = "") -> None:
        self.sql("INSERT INTO hierarchy_edits (edit_type, source_task_id, target_task_id, "
                 "corpus_name, detail) VALUES (?, ?, ?, ?, ?)",
                 kind, source, target, self.name, detail)

    def tasks(self) -> list[tuple]:
        """(label, status, reviewer's label, parent's label, units) of every stored task."""
        return self.sql(
            "SELECT label, status, edited_label, (SELECT label FROM task_decisions p "
            "WHERE p.task_id = t.parent_task_id), (SELECT group_concat(unit_id, ' ') FROM "
            "(SELECT unit_id FROM task_unit_links l WHERE l.task_id = t.task_id ORDER BY 1)) "
            "FROM task_decisions t ORDER BY label")


@pytest.fixture()
async def corpus(tmp_path: Path) -> Corpus:
    made = Corpus(tmp_path)
    made.extract(Leading="u1 u2", Motions="u3 u4", Junk="u5 u6")
    await made.discover()
    return made


async def test_the_same_source_gives_the_same_task_ids_anywhere(tmp_path: Path) -> None:
    found = []
    for machine in ("one", "two"):
        corpus = Corpus(tmp_path / machine)
        corpus.extract(Leading="u1", Motions="u2")
        await corpus.discover()
        found.append(corpus.ids())
    assert found[0] == found[1]
    # Pinned: a changed rule would orphan every stored decision.
    assert found[0]["Leading"] == "b1d4a856-4588-59f5-b75b-2fc697bac76d"

    other = Corpus(tmp_path, "other")
    other.extract(Leading="u1")
    await other.discover()
    assert other.ids()["Leading"] != found[0]["Leading"]


async def test_a_rerun_keeps_every_decision_and_adds_no_twin(corpus: Corpus) -> None:
    before = corpus.ids()
    corpus.decide("Leading", "approved")
    corpus.decide("Junk", "rejected")
    corpus.decide("Motions", "edited", "Motion practice")

    for _ in range(2):
        job = await corpus.discover()
        assert corpus.tasks() == [
            ("Junk", "rejected", None, None, "u5 u6"),
            ("Leading", "approved", None, None, "u1 u2"),
            ("Motions", "edited", "Motion practice", None, "u3 u4"),
        ]
        assert corpus.ids() == before
    assert {t.label: t.review_status for t in job.task_hierarchy.tasks} == {
        "Junk": "rejected", "Leading": "approved", "Motion practice": "edited"}
    assert json.loads((corpus.dir / "discovery_diff.json").read_text()) == []


async def test_a_task_with_a_new_unit_keeps_its_decision_and_gains_the_unit(
    corpus: Corpus
) -> None:
    corpus.decide("Leading", "approved")
    corpus.extract(Leading="u1 u2 u7", Motions="u3 u4", Junk="u5 u6")
    await corpus.discover()
    assert ("Leading", "approved", None, None, "u1 u2 u7") in corpus.tasks()


async def test_deleted_and_merged_tasks_stay_gone(corpus: Corpus) -> None:
    ids = corpus.ids()
    corpus.decide("Motions", "approved")
    # The rows as the hierarchy-edit route leaves them.
    corpus.sql("UPDATE task_unit_links SET task_id = ? WHERE task_id = ?",
               ids["Motions"], ids["Leading"])
    corpus.sql("DELETE FROM task_unit_links WHERE task_id = ?", ids["Junk"])
    corpus.sql("DELETE FROM task_decisions WHERE label IN ('Junk', 'Leading')")
    corpus.edit("merge", ids["Leading"], ids["Motions"])
    corpus.edit("delete", ids["Junk"], None, "Deleted task: Junk")

    for _ in range(2):
        await corpus.discover()
        (task,) = corpus.tasks()
        assert task == ("Motions", "approved", None, None, "u1 u2 u3 u4")


async def test_units_of_a_deleted_task_join_no_other_task_but_stray_units_do(
    corpus: Corpus
) -> None:
    ids = corpus.ids()
    # Motions went into Junk, then Junk was deleted: neither one's units may move.
    merge(corpus, "Motions", "Junk")
    corpus.sql("DELETE FROM task_unit_links WHERE task_id = ?", ids["Junk"])
    corpus.sql("DELETE FROM task_decisions WHERE label = 'Junk'")
    corpus.edit("delete", ids["Junk"], None, "Deleted task: Junk")
    corpus.decide("Leading", "approved")
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "Junk": "u5 u6", "": "u9"})

    for _ in range(2):
        job = await corpus.discover()
        assert corpus.tasks() == [("Leading", "approved", None, None, "u1 u2 u9")]
        assert set(job.orphan_unit_ids) >= {"u3", "u4", "u5", "u6"}


async def api_call(corpus: Corpus, method: str, path: str, body: dict | None = None):  # noqa: ANN201
    """Ask the API what the reviewer's screen asks it, about this corpus."""
    from httpx import ASGITransport, AsyncClient

    from api import main

    main.configure(output_dir=corpus.tmp)
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test") as api:
        answer = await api.request(method, f"/api/v1/corpus/{corpus.name}/{path}", json=body)
    assert answer.status_code < 300, answer.text
    return answer.json() if answer.content else None


async def delete(corpus: Corpus, label: str) -> None:
    """Delete a task through the API, as the reviewer does."""
    await api_call(corpus, "DELETE", f"tasks/{corpus.ids()[label]}")


async def merge_by_api(corpus: Corpus, source: str, target: str) -> None:
    ids = corpus.ids()
    await api_call(corpus, "POST", "tasks/hierarchy-edit", {
        "edit_type": "merge", "source_task_id": ids[source], "target_task_id": ids[target]})


def give_old_ids(corpus: Corpus) -> None:
    """The IDs a version before stable IDs left: random, in review.db and in the output files."""
    for label, old in corpus.ids().items():
        new = f"random-{label}"
        for table, column in (("task_decisions", "task_id"), ("task_decisions", "parent_task_id"),
                              ("task_unit_links", "task_id"), ("contradictions", "task_id")):
            corpus.sql(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", new, old)
        for name in ("discovery.json", "task_tree.json"):
            file = corpus.dir / name
            file.write_text(file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.mark.parametrize("when", ["before the upgrade", "after it", "after a run"])
async def test_a_merge_of_a_task_with_an_old_id_stays(corpus: Corpus, when: str) -> None:
    give_old_ids(corpus)
    if when == "after a run":
        await corpus.discover()
    await merge_by_api(corpus, "Junk", "Motions")
    if when == "before the upgrade":  # that version kept only the ID of the merged task
        corpus.sql("DROP TABLE IF EXISTS removed_task_labels")
    corpus.extract(Leading="u1 u2", Motions="u3 u4", Junk="u5 u6 u7")
    for _ in range(3):
        job = await corpus.discover()
        assert [(t[0], t[4]) for t in corpus.tasks()] == [
            ("Leading", "u1 u2"), ("Motions", "u3 u4 u5 u6 u7")]
        assert job.orphan_unit_ids == []


@pytest.mark.parametrize(("state", "why"), [
    ("missing", "is missing"), ("damaged", "cannot be read"), ("no tasks", "cannot be read"),
    ("a folder", "cannot be read"), ("another run", "comes from another run"), ("intact", None)])
async def test_a_run_says_when_it_cannot_keep_an_older_merge(
    corpus: Corpus, caplog: pytest.LogCaptureFixture, state: str, why: str | None,
) -> None:
    await corpus.discover()
    file = corpus.dir / "discovery.json"
    of_another_run = file.read_text(encoding="utf-8")
    give_old_ids(corpus)
    await merge_by_api(corpus, "Junk", "Motions")
    corpus.sql("DROP TABLE IF EXISTS removed_task_labels")  # as the version before the upgrade
    if state in ("missing", "a folder"):
        file.unlink()
        if state == "a folder":
            file.mkdir()
    elif state != "intact":
        file.write_text({"damaged": "{", "no tasks": "{}", "another run": of_another_run}[state],
                        encoding="utf-8")
    caplog.clear()
    await recover_removed_labels(corpus.dir / "review.db", corpus.name, file)
    assert [r.getMessage() for r in caplog.records if r.levelname == "WARNING"] == ([] if not why else [
        f"discovery.json of corpus 'c' {why}; older merges that may come undone: 1"])
    assert str(corpus.tmp) not in caplog.text


async def test_a_run_without_an_older_merge_says_nothing(
    corpus: Corpus, caplog: pytest.LogCaptureFixture,
) -> None:
    await merge_by_api(corpus, "Junk", "Motions")
    (corpus.dir / "discovery.json").unlink()
    await corpus.discover()
    assert "older merge" not in caplog.text


@pytest.mark.parametrize("target", ["Junk", "Motions", "By hand"])
async def test_a_merge_stays_when_the_source_drops_the_targets_heading(
    corpus: Corpus, target: str
) -> None:
    corpus.decide("Leading", "approved")
    if target == "By hand":
        await api_call(corpus, "POST", "tasks", {"label": target})
    merged = "Motions" if target == "Junk" else "Junk"
    await merge_by_api(corpus, merged, target)
    sections = {"Leading": "u1 u2", "Motions": "u3 u4", "Junk": "u5 u6"}
    left = {name: ids for name, ids in sections.items() if name != target}
    corpus.extract(**left)
    for _ in range(3):
        await corpus.discover()
        assert {t[0]: t[4] for t in corpus.tasks()} == {
            "Leading": "u1 u2", target: left[merged],
            **({"Motions": "u3 u4"} if target == "By hand" else {})}
        assert await shown(corpus) == dict.fromkeys((t[0] for t in corpus.tasks()), False)


@pytest.mark.parametrize("how", ["rejected", "moved", "merged into"])
async def test_a_task_somebody_touched_keeps_its_units_without_its_heading(
    corpus: Corpus, how: str
) -> None:
    ids = corpus.ids()
    corpus.decide("Leading", "approved")
    if how == "rejected":
        corpus.decide("Junk", "rejected")
    elif how == "moved":
        await api_call(corpus, "POST", "tasks/hierarchy-edit", {
            "edit_type": "move", "source_task_id": ids["Junk"], "target_task_id": ids["Motions"]})
    else:
        await merge_by_api(corpus, "Motions", "Junk")
    before = corpus.tasks()
    # "Junk" loses its heading but not its units; u4 moves to a new section.
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3", "": "u5 u6", "Fresh": "u4"})
    for _ in range(3):
        await corpus.discover()
        after = {t[0]: t[1:] for t in corpus.tasks()}
        assert after.pop("Fresh") == ("unreviewed", None, None, "u4")
        assert after == {t[0]: (*t[1:4], t[4].replace(" u4", "")) for t in before}


@pytest.mark.parametrize("how", ["rejected", "merged into"])
async def test_a_task_somebody_shaped_keeps_a_unit_that_lost_its_section(
    corpus: Corpus, how: str
) -> None:
    corpus.decide("Leading", "approved")
    if how == "rejected":
        corpus.decide("Junk", "rejected")
    else:
        await merge_by_api(corpus, "Motions", "Junk")
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "Junk": "u5", "": "u6"})
    await corpus.discover()
    tasks = {t[0]: t[4] for t in corpus.tasks()}
    assert (tasks["Leading"], tasks["Junk"].split()[-1]) == ("u1 u2", "u6")
    assert (await shown(corpus))["Junk"] is True


async def test_an_untouched_parent_kept_for_its_subtask_gives_up_its_units(nested: Corpus) -> None:
    nested.decide("Leading", "approved")
    nested.extract(**{"Motions__Leading": "u1 u2", "Fresh": "u7", "": "u3 u4"})
    await nested.discover()
    placed = [u for t in nested.tasks() for u in (t[4] or "").split()]
    assert sorted(placed) == ["u1", "u2", "u3", "u4", "u7"]
    assert {t[0]: t[3] for t in nested.tasks()} == {
        "Fresh": None, "Leading": "Motions", "Motions": None}


@pytest.mark.parametrize("status", ["approved", "rejected"])
@pytest.mark.parametrize("heading", ["Junk", "Motions"])
async def test_a_task_decided_during_a_run_keeps_the_units_it_was_decided_with(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch, status: str, heading: str
) -> None:
    # The run finds u5 without a section, and maybe no longer finds Junk.
    corpus.extract(**{"Leading": "u1 u2", heading: "u6", "": "u5"})
    await discover_while(corpus, monkeypatch, lambda: corpus.decide("Junk", status))
    for _ in range(2):
        tasks = {t[0]: t[4] for t in corpus.tasks()}
        assert (tasks["Leading"], tasks["Junk"].split()[0]) == ("u1 u2", "u5")
        await corpus.discover()


@pytest.mark.parametrize("how", ["moved", "merged into"])
async def test_a_task_somebody_shaped_is_not_merged_away_by_a_run(corpus: Corpus, how: str) -> None:
    ids = corpus.ids()
    if how == "moved":
        await api_call(corpus, "POST", "tasks/hierarchy-edit", {
            "edit_type": "move", "source_task_id": ids["Junk"], "target_task_id": ids["Motions"]})
    else:
        await merge_by_api(corpus, "Motions", "Junk")
    job = await corpus.discover()
    assert ids["Junk"] in job.metadata["locked_task_ids"]
    assert ids["Leading"] not in job.metadata["locked_task_ids"]


async def test_the_target_of_a_merge_made_during_a_run_stays(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.extract(Leading="u1 u2", Junk="u5 u6")  # this run no longer finds Motions
    await discover_while(corpus, monkeypatch, lambda: merge(corpus, "Junk", "Motions"))
    for _ in range(3):
        assert {t[0]: t[4] for t in corpus.tasks()} == {"Leading": "u1 u2", "Motions": "u5 u6"}
        await corpus.discover()


@pytest.mark.parametrize("label", ["Junk", "Scrap"])
async def test_a_removed_task_stays_gone_under_both_its_labels(corpus: Corpus, label: str) -> None:
    give_old_ids(corpus)
    corpus.decide("Junk", "edited", "Scrap")
    await delete(corpus, "Junk")
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", label: "u5 u6"})
    job = await corpus.discover()
    assert [(t[0], t[4]) for t in corpus.tasks()] == [("Leading", "u1 u2"), ("Motions", "u3 u4")]
    assert set(job.orphan_unit_ids) == {"u5", "u6"}


@pytest.mark.parametrize("merged_first", [False, True])
async def test_a_stray_unit_of_a_deleted_task_joins_no_other_task(
    corpus: Corpus, merged_first: bool
) -> None:
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "Junk": "u5 u6", "": "u9"})
    await corpus.discover()
    assert corpus.tasks()[1] == ("Leading", "unreviewed", None, None, "u1 u2 u9")
    corpus.decide("Motions", "approved")
    corpus.sql("DROP TABLE deleted_task_units")  # a review.db from before that table existed
    if merged_first:
        merge(corpus, "Leading", "Junk")
        await delete(corpus, "Junk")
        left = []
    else:
        await delete(corpus, "Leading")
        left = [("Junk", "unreviewed", None, None, "u5 u6")]

    for _ in range(2):
        job = await corpus.discover()
        assert corpus.tasks() == [*left, ("Motions", "approved", None, None, "u3 u4")]
        assert set(job.orphan_unit_ids) >= {"u1", "u2", "u9"}

    # A section that names the unit still takes it.
    corpus.extract(Motions="u3 u4 u9", Leading="u1 u2", Junk="u5 u6")
    await corpus.discover()
    assert corpus.tasks()[-1] == ("Motions", "approved", None, None, "u3 u4 u9")


async def test_a_stray_unit_of_a_task_deleted_during_a_run_joins_no_other_task(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "": "u9"})
    ids = corpus.ids()

    def delete_row() -> None:
        corpus.sql("DELETE FROM task_unit_links WHERE task_id = ?", ids["Leading"])
        corpus.sql("DELETE FROM task_decisions WHERE label = 'Leading'")
        corpus.edit("delete", ids["Leading"], None, "Deleted task: Leading")

    await discover_while(corpus, monkeypatch, delete_row)  # this run is the first to place u9
    for _ in range(2):
        job = await corpus.discover()
        assert corpus.tasks() == [("Motions", "unreviewed", None, None, "u3 u4")]
        assert set(job.orphan_unit_ids) == {"u1", "u2", "u9"}


async def test_a_stray_unit_a_run_was_moving_stays_out_once_its_task_is_deleted(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stub model sends strays to the first task, so a new order moves u9 to Motions."""
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3", "": "u9"})
    await corpus.discover()
    assert corpus.tasks()[0] == ("Leading", "unreviewed", None, None, "u1 u2 u9")
    corpus.decide("Motions", "approved")
    corpus.extract(**{"Motions": "u3", "Leading": "u1 u2", "": "u9"})
    ids = corpus.ids()

    def delete_row() -> None:  # as the delete route leaves the rows
        corpus.sql("INSERT INTO deleted_task_units (corpus_name, task_id, unit_id) "
                   "SELECT corpus_name, task_id, unit_id FROM task_unit_links WHERE task_id = ?",
                   ids["Leading"])
        corpus.sql("DELETE FROM task_unit_links WHERE task_id = ?", ids["Leading"])
        corpus.sql("DELETE FROM task_decisions WHERE label = 'Leading'")
        corpus.edit("delete", ids["Leading"], None, "Deleted task: Leading")

    await discover_while(corpus, monkeypatch, delete_row)
    for _ in range(2):
        assert corpus.tasks() == [("Motions", "approved", None, None, "u3")]
        assert corpus.sql("SELECT unit_id_a, unit_id_b FROM contradictions") == []
        job = await corpus.discover()
        assert set(job.orphan_unit_ids) == {"u1", "u2", "u9"}


async def test_units_are_orphans_when_every_task_is_deleted(tmp_path: Path) -> None:
    corpus = Corpus(tmp_path)
    corpus.extract(**{"Leading": "u1", "": "u9"})
    await corpus.discover()
    await delete(corpus, "Leading")
    job = await corpus.discover()
    assert corpus.tasks() == []
    assert set(job.orphan_unit_ids) == {"u1", "u9"}


async def shown(corpus: Corpus) -> dict[str, bool]:
    """Label -> whether the task tree, the task page and task_tree.json flag orphan units."""
    from api import main
    from api.routes.discovery import get_task, get_task_tree

    main.configure(output_dir=corpus.tmp)
    rows = await get_task_tree(corpus.name)
    tree = {row["label"]: row["has_orphans"] for row in rows}
    assert tree == {r["label"]: (await get_task(corpus.name, r["id"])).has_orphans for r in rows}
    file = json.loads((corpus.dir / "task_tree.json").read_text(encoding="utf-8"))
    assert tree == {row["label"]: row["has_orphans"] for row in file}
    return tree


@pytest.mark.parametrize("status", ["approved", "unreviewed", "rejected"])
async def test_a_task_that_holds_stray_units_says_so(corpus: Corpus, status: str) -> None:
    assert await shown(corpus) == {"Junk": False, "Leading": False, "Motions": False}

    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "": "u9"})
    await corpus.discover()
    corpus.decide("Leading", status)
    for _ in range(2):
        job = await corpus.discover()
        assert corpus.tasks()[0] == ("Leading", status, None, None, "u1 u2 u9")
        assert await shown(corpus) == {"Leading": True, "Motions": False}
        assert job.orphan_unit_ids == ["u9"]

    # The source now names a section for it, so it is no longer a stray.
    corpus.extract(Leading="u1 u2 u9", Motions="u3 u4")
    await corpus.discover()
    assert await shown(corpus) == {"Leading": False, "Motions": False}


async def test_a_tasks_units_say_which_are_strays_or_name_a_jurisdiction(corpus: Corpus) -> None:
    from api.routes.discovery import get_task_units

    corpus.extract(**{"Leading": "u1 u2", "": "u9"})
    path = corpus.dir / "extraction.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["units"][0]["text"] = "Leading questions vary; most jurisdictions allow them on cross."
    path.write_text(json.dumps(data), encoding="utf-8")
    await corpus.discover()
    await shown(corpus)
    units = await get_task_units(corpus.name, corpus.ids()["Leading"])
    assert {u["id"]: (u["is_orphan"], u["is_jurisdiction_sensitive"]) for u in units} == {
        "u1": (False, True), "u2": (False, False), "u9": (True, False)}


async def test_a_task_says_when_a_unit_names_a_jurisdiction(corpus: Corpus) -> None:
    from api import main
    from api.routes.discovery import get_task, get_task_tree

    main.configure(output_dir=corpus.tmp)

    async def marked() -> dict[str, bool]:
        rows = await get_task_tree(corpus.name)
        tree = {row["label"]: row["is_jurisdiction_sensitive"] for row in rows}
        assert tree == {row["label"]: (await get_task(corpus.name, row["id"])).is_jurisdiction_sensitive
                        for row in rows}
        return tree

    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4"})
    path = corpus.dir / "extraction.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["units"][0]["text"] = "Leading questions vary; most jurisdictions allow them on cross."
    path.write_text(json.dumps(data), encoding="utf-8")
    await corpus.discover()
    assert await marked() == {"Leading": True, "Motions": False}
    merge(corpus, "Leading", "Motions")  # the marker follows the unit, without a new run
    assert await marked() == {"Motions": True}


async def test_stray_units_follow_a_merge(corpus: Corpus) -> None:
    corpus.extract(**{"Leading": "u1 u2", "Motions": "u3 u4", "": "u9"})
    await corpus.discover()
    merge(corpus, "Leading", "Motions")
    await corpus.discover()
    assert corpus.tasks() == [("Motions", "unreviewed", None, None, "u1 u2 u3 u4 u9")]
    assert await shown(corpus) == {"Motions": True}


async def test_a_cross_source_merge_keeps_the_stray_flag() -> None:
    def task(task_id: str, confidence: float, **more: object) -> DiscoveredTask:
        return DiscoveredTask(id=task_id, label=task_id, folio_iri="iri", confidence=confidence,
                              metadata={"source_file": task_id}, **more)

    job = DiscoveryJob(corpus_name="c", source_dir=Path("."), orphan_unit_ids=["u9"])
    job.task_hierarchy = TaskHierarchy(
        tasks=[task("a", 0.9), task("b", 0.5, has_orphans=True)],
        task_unit_links={"a": ["u1"], "b": ["u9"]}, unit_task_links={"u1": ["a"], "u9": ["b"]})
    job = await CrossSourceMergingStage().execute(job)
    assert [(t.id, t.has_orphans) for t in job.task_hierarchy.tasks] == [("a", True)]


@pytest.mark.parametrize("status", ["approved", "unreviewed"])
async def test_a_moved_task_stays_where_the_reviewer_put_it(corpus: Corpus, status: str) -> None:
    ids = corpus.ids()
    corpus.decide("Leading", status)
    corpus.sql("UPDATE task_decisions SET parent_task_id = ? WHERE label = 'Leading'",
               ids["Motions"])
    corpus.edit("move", ids["Leading"], ids["Motions"])
    await corpus.discover()
    assert ("Leading", status, None, "Motions", "u1 u2") in corpus.tasks()


async def test_a_section_gone_from_the_source_leaves_no_unreviewed_task(corpus: Corpus) -> None:
    corpus.decide("Junk", "approved")
    corpus.sql("UPDATE task_decisions SET reviewer_note = 'ask Ann' WHERE label = 'Motions'")
    corpus.extract(Other="u8 u9")
    await corpus.discover()
    # Decided and noted tasks stay, without units that no longer exist.
    assert [t[:2] + t[4:] for t in corpus.tasks()] == [
        ("Junk", "approved", None), ("Motions", "unreviewed", None),
        ("Other", "unreviewed", "u8 u9")]
    assert corpus.sql("SELECT DISTINCT unit_id_a FROM contradictions") == [("u8",)]


async def test_a_resolved_contradiction_survives_and_is_not_raised_again(corpus: Corpus) -> None:
    corpus.sql("UPDATE contradictions SET resolution = 'keep_a', resolver_note = 'A controls'")
    before = corpus.sql("SELECT * FROM contradictions ORDER BY id")
    await corpus.discover()
    assert corpus.sql("SELECT * FROM contradictions ORDER BY id") == before


async def test_a_parent_loop_is_broken_so_the_tree_still_shows_both_tasks(corpus: Corpus) -> None:
    ids = corpus.ids()
    # The source nests Motions under Leading; the reviewer had put Leading under Motions.
    corpus.sql("UPDATE task_decisions SET parent_task_id = ? WHERE label = 'Leading'",
               ids["Motions"])
    corpus.edit("move", ids["Leading"], ids["Motions"])
    corpus.extract(Leading="u1 u2", Leading__Motions="u3 u4")
    await corpus.discover()
    assert {t[0]: t[3] for t in corpus.tasks()} == {"Leading": "Motions", "Motions": None}


async def test_a_heading_repeated_in_another_place_keeps_its_units(tmp_path: Path) -> None:
    corpus = Corpus(tmp_path)
    # Motions comes first: the stub model sends every stray unit there.
    corpus.extract(Motions="u3", Leading="u1", LEADING="u2")
    await corpus.discover()
    assert [(t[0], t[4]) for t in corpus.tasks()] == [("Leading", "u1 u2"), ("Motions", "u3")]
    corpus.edit("delete", corpus.ids()["Leading"], None, "Deleted task: Leading")
    corpus.sql("DELETE FROM task_decisions WHERE label = 'Leading'")
    await corpus.discover()
    assert [t[0] for t in corpus.tasks()] == ["Motions"]


@pytest.mark.parametrize("recorded_id", [None, "random-id-of-an-older-version"])
async def test_a_repeated_heading_that_was_deleted_gives_no_unit_to_another_task(
    tmp_path: Path, recorded_id: str | None
) -> None:
    corpus = Corpus(tmp_path)
    corpus.extract(Leading="u1", Motions="u2", MOTIONS="u3")
    await corpus.discover()
    deleted = corpus.ids()["Motions"]
    corpus.sql("DELETE FROM task_unit_links WHERE task_id = ?", deleted)
    corpus.sql("DELETE FROM task_decisions WHERE task_id = ?", deleted)
    corpus.edit("delete", recorded_id or deleted, None, "Deleted task: Motions")
    for _ in range(2):
        job = await corpus.discover()
        assert [(t[0], t[4]) for t in corpus.tasks()] == [("Leading", "u1")]
        assert set(job.orphan_unit_ids) == {"u2", "u3"}


async def test_a_subsection_of_a_repeated_heading_joins_the_task_that_stays(tmp_path: Path) -> None:
    corpus = Corpus(tmp_path)
    corpus.extract(Leading="u1", LEADING="u2", LEADING__Tone="u3")
    await corpus.discover()
    assert {t[0]: t[3] for t in corpus.tasks()} == {"Leading": None, "Tone": "Leading"}
    corpus.edit("delete", corpus.ids()["Leading"], None, "Deleted task: Leading")
    corpus.sql("DELETE FROM task_decisions WHERE label = 'Leading'")
    await corpus.discover()
    assert {t[0]: t[3] for t in corpus.tasks()} == {"Tone": None}


@pytest.fixture()
async def nested(tmp_path: Path) -> Corpus:
    made = Corpus(tmp_path)
    made.extract(Motions="u3 u4", Motions__Leading="u1 u2", Target="u7 u8")
    await made.discover()
    return made


@pytest.mark.parametrize("status", ["rejected", "approved", "unreviewed"])
async def test_a_subtask_keeps_its_parent_whatever_was_decided(nested: Corpus, status: str) -> None:
    nested.decide("Leading", status)
    for _ in range(2):
        await nested.discover()
        assert ("Leading", status, None, "Motions", "u1 u2") in nested.tasks()


def merge(corpus: Corpus, source: str, target: str) -> None:
    """As the hierarchy-edit route leaves the rows."""
    ids = corpus.ids()
    for table, column in (("task_unit_links", "task_id"), ("contradictions", "task_id"),
                          ("task_decisions", "parent_task_id")):
        corpus.sql(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", ids[target], ids[source])
    corpus.sql("DELETE FROM task_decisions WHERE label = ?", source)
    corpus.edit("merge", ids[source], ids[target])


async def test_subtasks_of_a_merged_task_stay_under_the_target(nested: Corpus) -> None:
    merge(nested, "Motions", "Target")
    for _ in range(2):
        await nested.discover()
        assert {t[0]: t[3] for t in nested.tasks()} == {"Leading": "Target", "Target": None}


async def discover_while(corpus: Corpus, monkeypatch: pytest.MonkeyPatch, edit) -> None:  # noqa: ANN001
    """Run discovery; the reviewer makes ``edit`` after it has read the earlier decisions."""
    original = _Disputes.execute

    async def execute(self, job):  # noqa: ANN001, ANN202
        edit()
        return await original(self, job)

    with monkeypatch.context() as patch:
        patch.setattr(_Disputes, "execute", execute)
        await corpus.discover()


async def test_a_move_made_during_a_run_stays(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = corpus.ids()

    def move() -> None:
        corpus.sql("UPDATE task_decisions SET parent_task_id = ? WHERE label = 'Leading'",
                   ids["Motions"])
        corpus.edit("move", ids["Leading"], ids["Motions"])

    await discover_while(corpus, monkeypatch, move)
    assert ("Leading", "unreviewed", None, "Motions", "u1 u2") in corpus.tasks()


async def test_a_delete_made_during_a_run_stays(
    nested: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = nested.ids()

    def delete() -> None:
        nested.sql("DELETE FROM task_unit_links WHERE task_id = ?", ids["Motions"])
        nested.sql("UPDATE task_decisions SET parent_task_id = NULL WHERE label = 'Leading'")
        nested.sql("DELETE FROM task_decisions WHERE label = 'Motions'")
        nested.edit("delete", ids["Motions"], None, "Deleted task: Motions")

    await discover_while(nested, monkeypatch, delete)
    for _ in range(2):
        assert [t[:1] + t[3:] for t in nested.tasks()] == [
            ("Leading", None, "u1 u2"), ("Target", None, "u7 u8")]
        assert nested.sql("SELECT 1 FROM contradictions WHERE task_id = ?", ids["Motions"]) == []
        assert nested.sql("SELECT 1 FROM task_unit_links WHERE task_id = ?", ids["Motions"]) == []
        await nested.discover()


async def test_a_merge_made_during_a_run_stays(
    nested: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = nested.ids()
    await discover_while(nested, monkeypatch, lambda: merge(nested, "Motions", "Target"))
    for _ in range(2):
        assert [t[:1] + t[3:] for t in nested.tasks()] == [
            ("Leading", "Target", "u1 u2"), ("Target", None, "u3 u4 u7 u8")]
        assert nested.sql("SELECT 1 FROM contradictions WHERE task_id = ?", ids["Motions"]) == []
        assert nested.sql("SELECT 1 FROM task_unit_links WHERE task_id = ?", ids["Motions"]) == []
        await nested.discover()
