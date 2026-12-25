"""A reviewer's whole path on one corpus: discover, decide, export, change the source, discover again.

The real discovery stages run, with a stub embedding model and no LLM. The decisions go through the
API, as the reviewer's screen sends them. No decision may change unless a person changes it.
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import re
import zipfile
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from httpx import ASGITransport, AsyncClient

from folio_insights.config import Settings
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span
from folio_insights.models.task import Contradiction
from folio_insights.pipeline.discovery.orchestrator import TaskDiscoveryOrchestrator
from folio_insights.pipeline.discovery.stages.base import DiscoveryStage
from folio_insights.pipeline.discovery.stages.content_clustering import ContentClusteringStage
from folio_insights.pipeline.discovery.stages.cross_source_merging import CrossSourceMergingStage
from folio_insights.pipeline.discovery.stages.heading_analysis import HeadingAnalysisStage
from folio_insights.pipeline.discovery.stages.hierarchy_construction import (
    HierarchyConstructionStage,
)

NAME = "trial-practice"
FIRST = {
    ("cross.md", "Cross-Examination"): [
        "Ask only leading questions on cross.", "Never ask a question you cannot answer."],
    ("cross.md", "Cross-Examination", "Impeachment"): [
        "Commit the witness to the prior statement.", "Confront with the deposition page.",
        "Impeach on every inconsistency.", "Impeach only on what matters."],
    ("cross.md", "Anecdotes"): [
        "The author once lost a hat in court.", "A bailiff laughed at the author."],
    ("cross.md", "Index"): ["Hearsay, see page 12.", "Objections, see page 40."],
    ("trial.md", "Openings"): [
        "Tell the jury a story.", "Promise only what you can prove."],
    ("trial.md", "Openings", "Visual Aids"): [
        "Clear every exhibit before opening.", "Test the projector the night before."],
    ("trial.md", "Closings"): ["Argue the instructions.", "Return to the theme."],
}


class _Words:
    """Texts are near when they share words."""

    def encode(self, texts: list[str], **_: object) -> np.ndarray:
        rows = np.zeros((len(texts), 256), dtype=np.float32)
        for row, text in zip(rows, texts, strict=True):
            for word in re.findall(r"[a-z]+", text.lower()):
                row[int(hashlib.md5(word.encode()).hexdigest(), 16) % 256] += 1
        return rows / np.linalg.norm(rows, axis=1, keepdims=True)


class _NoFolio:
    def get_concept(self, iri: str) -> None:
        return None


class _Dispute(DiscoveryStage):
    """The two units on impeachment that disagree, wherever they are."""

    name = "contradiction_detection"

    async def execute(self, job):  # noqa: ANN001, ANN202
        pair = [unit_id("Impeach on every inconsistency."), unit_id("Impeach only on what matters.")]
        job.contradictions = [
            Contradiction(task_id=task, unit_id_a=pair[0], unit_id_b=pair[1], nli_score=0.9,
                          contradiction_type="full")
            for task, units in job.task_hierarchy.task_unit_links.items() if set(pair) <= set(units)]
        return job


def unit_id(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class Reviewer:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.dir = tmp, tmp / NAME
        self.dir.mkdir()

    def extract(self, sections: dict[tuple[str, ...], list[str]]) -> None:
        units = [
            KnowledgeUnit(
                id=unit_id(text), text=text, unit_type=KnowledgeType.ADVICE, source_file=file,
                original_span=Span(start=0, end=len(text), source_file=file), confidence=0.9,
                source_section=path).model_dump(mode="json")
            for (file, *path), texts in sections.items() for text in texts]
        (self.dir / "extraction.json").write_text(json.dumps({"units": units}), encoding="utf-8")

    async def discover(self) -> None:
        clusters = ContentClusteringStage()
        clusters._get_llm = lambda: None  # type: ignore[method-assign]
        hierarchy = HierarchyConstructionStage(folio_service=_NoFolio())
        hierarchy._get_llm = lambda: None  # type: ignore[method-assign]
        await TaskDiscoveryOrchestrator(
            Settings(_env_file=None, output_dir=self.tmp), db_path=self.dir / "review.db",
            stages=[HeadingAnalysisStage(), clusters, hierarchy, CrossSourceMergingStage(),
                    _Dispute()],
        ).run(NAME)

    async def api(self, method: str, path: str, body: dict | None = None):  # noqa: ANN201
        from api import main

        main.configure(output_dir=self.tmp)
        async with AsyncClient(
            transport=ASGITransport(app=main.app), base_url="http://test/api/v1") as client:
            answer = await client.request(method, path, json=body)
        assert answer.status_code < 300, answer.text
        if answer.headers.get("content-type") == "application/zip":
            return zipfile.ZipFile(io.BytesIO(answer.content))
        return answer.json() if answer.content else None

    async def tasks(self) -> dict[str, dict]:
        """Label -> the task as the tree shows it, with its parent's label and its units' texts."""
        nodes, found = list(await self.api("GET", f"/corpus/{NAME}/tasks/tree")), []
        while nodes:
            found.append(nodes.pop())
            nodes += found[-1]["children"]
        label = {n["id"]: n["label"] for n in found}
        assert len(set(label.values())) == len(label)
        return {n["label"]: {
            "id": n["id"], "status": n["review_status"], "parent": label.get(n["parent_id"]),
            "units": {u["edited_text"] or u["text"]
                      for u in await self.api("GET", f"/corpus/{NAME}/tasks/{n['id']}/units")},
        } for n in found}

    async def decide(self, label: str, status: str, edited: str | None = None) -> None:
        task = (await self.tasks())[label]["id"]
        await self.api("POST", f"/corpus/{NAME}/tasks/{task}/review",
                       {"status": status, "edited_label": edited})

    async def put(self, kind: str, label: str, target: str) -> int:
        tasks = await self.tasks()
        done = await self.api("POST", f"/corpus/{NAME}/tasks/hierarchy-edit", {
            "edit_type": kind, "source_task_id": tasks[label]["id"],
            "target_task_id": tasks[target]["id"]})
        return done["undo_id"]

    async def decide_unit(self, text: str, status: str, edited: str | None = None) -> None:
        await self.api("POST", f"/units/{unit_id(text)}/review?corpus={NAME}",
                       {"status": status, "edited_text": edited})

    async def exports(self) -> list[str]:
        """The approved outline, from the export button and from the command line."""
        from folio_insights.cli import cli

        bundle = await self.api("POST", f"/corpus/{NAME}/export/bundle", {"formats": ["md"]})
        done = CliRunner().invoke(cli, [
            "export", NAME, "-o", str(self.tmp), "-f", "md", "--no-validate"])
        assert done.exit_code == 0, done.output
        [outline] = [n for n in bundle.namelist() if n.startswith("folio-insights")]
        return [bundle.read(outline).decode(),
                (self.dir / "task-hierarchy.md").read_text(encoding="utf-8")]


@pytest.fixture()
async def reviewed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Reviewer:
    """The corpus after one run and one sitting of the reviewer."""
    monkeypatch.setattr("folio_insights.services.task_clustering._get_model", _Words)
    r = Reviewer(tmp_path)
    r.extract(FIRST)
    await r.discover()
    assert set(await r.tasks()) == {path[-1] for path in FIRST}

    await r.decide("Cross-Examination", "approved")
    await r.decide("Openings", "edited", "Opening Statements")
    await r.decide("Index", "rejected")
    await r.put("move", "Visual Aids", "Closings")
    await r.put("merge", "Impeachment", "Closings")  # by mistake, then on to the right task
    await r.put("merge", "Closings", "Cross-Examination")
    anecdotes = (await r.tasks())["Anecdotes"]["id"]
    await r.api("DELETE", f"/corpus/{NAME}/tasks/{anecdotes}")
    await r.api("POST", f"/corpus/{NAME}/tasks", {"label": "Ethics"})
    [dispute] = await r.api("GET", f"/corpus/{NAME}/contradictions")
    await r.api("POST", f"/corpus/{NAME}/contradictions/{dispute['id']}/resolve",
                {"resolution": "prefer_b"})
    await r.decide_unit("Never ask a question you cannot answer.", "rejected")
    await r.decide_unit("Tell the jury a story.", "edited", "Tell the jury one story.")
    return r


#: The source as it may look at the next run.
CHANGES = {
    "the same": FIRST,
    "a new edition": {
        **{path: [*texts, f"A new tip on {path[-1].lower()}."] for path, texts in FIRST.items()},
        ("trial.md", "Verdicts"): ["Poll the jury.", "Move for judgment."]},
    "other headings": {(file, "Part One", path[-1] + " Revised"): texts
                       for (file, *path), texts in FIRST.items()},
    "no headings": {(file,): [t for (f, *_), texts in FIRST.items() if f == file for t in texts]
                    for file in ("cross.md", "trial.md")},
}


@pytest.mark.parametrize("change", CHANGES)
async def test_an_undone_merge_and_move_leave_no_trace(reviewed: Reviewer, change: str) -> None:
    before = await reviewed.tasks()
    for kind, target in (("merge", "Cross-Examination"), ("move", "Ethics")):
        undo_id = await reviewed.put(kind, "Opening Statements", target)
        assert await reviewed.tasks() != before
        await reviewed.api("POST", f"/corpus/{NAME}/undo/{undo_id}")
        assert await reviewed.tasks() == before

    reviewed.extract(CHANGES[change])
    await reviewed.discover()
    kept = (await reviewed.tasks())["Opening Statements"]
    assert (kept["status"], kept["parent"]) == ("edited", None)
    assert {"Tell the jury one story.", "Promise only what you can prove."} <= kept["units"]


@pytest.mark.parametrize("change", CHANGES)
async def test_no_decision_is_lost(reviewed: Reviewer, change: str) -> None:
    cross = {t for path in (("Cross-Examination",), ("Cross-Examination", "Impeachment"))
             for t in FIRST[("cross.md", *path)]} | set(FIRST[("trial.md", "Closings")])
    gone = set(FIRST[("cross.md", "Anecdotes")])

    for run in range(3):
        if run:
            reviewed.extract(CHANGES[change])
            await reviewed.discover()
        tasks = await reviewed.tasks()

        assert {label: tasks[label]["status"] for label in (
            "Cross-Examination", "Opening Statements", "Index", "Ethics")} == {
            "Cross-Examination": "approved", "Opening Statements": "edited",
            "Index": "rejected", "Ethics": "unreviewed"}
        assert tasks["Visual Aids"]["parent"] == "Cross-Examination"  # Closings' place
        assert not {"Openings", "Impeachment", "Closings", "Anecdotes"} & set(tasks)
        assert cross <= tasks["Cross-Examination"]["units"]
        assert {"Tell the jury one story.", "Promise only what you can prove."} <= (
            tasks["Opening Statements"]["units"])
        for label, task in tasks.items():  # a deleted task's units join no task by nearness
            if not label.endswith("Revised"):
                assert not gone & task["units"], label
        disputes = await reviewed.api("GET", f"/corpus/{NAME}/contradictions")
        assert [d["resolution"] for d in disputes
                if d["task_id"] == tasks["Cross-Examination"]["id"]] == ["prefer_b"]

        for outline in await reviewed.exports():
            assert "Cross-Examination" in outline
            assert "Opening Statements" in outline
            assert "Tell the jury one story." in outline
            assert "Commit the witness to the prior statement." in outline
            assert "Never ask a question you cannot answer." not in outline
            for left_out in ("Index", "Anecdotes", "Ethics", "Visual Aids"):
                assert left_out not in outline


@pytest.mark.parametrize("seed", range(12))
async def test_random_reviews_and_sources_lose_no_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    monkeypatch.setattr("folio_insights.services.task_clustering._get_model", _Words)
    pick = random.Random(seed)
    r = Reviewer(tmp_path)
    r.extract(FIRST)
    await r.discover()
    texts = [t for section in FIRST.values() for t in section]
    found_as: dict[str, str] = {}  # task ID -> the source's own label for it
    removed: set[str] = set()  # those labels, for tasks merged away or deleted
    shaped: set[str] = set()  # IDs of moved tasks and merge targets

    for _ in range(4):
        for _ in range(pick.randint(1, 3)):
            tasks = await r.tasks()
            for label, task in tasks.items():
                found_as.setdefault(task["id"], label)
            if len(tasks) < 3:
                break
            label, other = pick.sample(sorted(tasks), 2)
            act = pick.choice(["approved", "rejected", "edited", "merge", "move", "delete"])
            if act in ("approved", "rejected", "edited"):
                await r.decide(label, act, f"{label}, edited" if act == "edited" else None)
            elif act == "delete":
                await r.api("DELETE", f"/corpus/{NAME}/tasks/{tasks[label]['id']}")
            elif act == "merge" or tasks[other]["parent"] is None:
                await r.put(act, label, other)
                shaped.add(tasks[other if act == "merge" else label]["id"])
            if act in ("merge", "delete"):
                removed.add(found_as[tasks[label]["id"]])

        before = {t["id"]: {**t, "label": label} for label, t in (await r.tasks()).items()}
        sections = [*FIRST, ("trial.md", "Verdicts"), ("trial.md",)]
        source: dict[tuple[str, ...], list[str]] = {}
        for text in texts:
            source.setdefault(pick.choice(sections), []).append(text)
        r.extract(source)
        await r.discover()

        tasks = await r.tasks()
        after = {t["id"]: {**t, "label": label} for label, t in tasks.items()}
        assert not removed & set(tasks)
        for task_id, was in before.items():
            if was["status"] == "unreviewed" and task_id not in shaped:
                continue
            now = after[task_id]
            assert (now["status"], now["label"]) == (was["status"], was["label"])
            if was["status"] != "unreviewed":
                assert now["parent"] == was["parent"]
            if was["status"] in ("approved", "edited"):
                assert was["units"] <= now["units"]
