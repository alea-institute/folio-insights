"""``discover`` run twice: identical inputs cost nothing, and changed ones are never ignored."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from folio_insights.config import Settings
from folio_insights.models.knowledge_unit import KnowledgeType, KnowledgeUnit, Span
from folio_insights.models.task import DiscoveredTask, TaskHierarchy
from folio_insights.pipeline.discovery.orchestrator import TaskDiscoveryOrchestrator
from folio_insights.pipeline.discovery.stages.base import DiscoveryStage


class _Paid(DiscoveryStage):
    """Counts its runs, as each would be a model call."""

    def __init__(self, name: str) -> None:
        self._name = name
        self.runs = 0
        self.crash = False

    @property
    def name(self) -> str:
        return self._name

    async def execute(self, job):  # noqa: ANN001, ANN202
        if self.crash:
            raise RuntimeError("stopped")
        self.runs += 1
        tasks = [DiscoveredTask(id=f"t-{u.text}", label=u.text) for u in job.knowledge_units]
        job.task_hierarchy = TaskHierarchy(tasks=tasks)
        return job


class Corpus:
    def __init__(self, tmp: Path) -> None:
        self.dir = tmp / "c"
        self.dir.mkdir()
        self.db = self.dir / "review.db"
        self.settings = Settings(_env_file=None, output_dir=tmp)
        self.stages = [_Paid("one"), _Paid("two")]
        self.last: TaskDiscoveryOrchestrator | None = None

    def extract(self, *texts: str) -> None:
        units = [KnowledgeUnit(id=t, text=t, original_span=Span(start=0, end=1, source_file="f"),
                               unit_type=KnowledgeType.ADVICE, source_file="f").model_dump(mode="json")
                 for t in texts]
        (self.dir / "extraction.json").write_text(json.dumps({"units": units}), encoding="utf-8")

    async def discover(self, **kwargs) -> list[str]:  # noqa: ANN003
        self.last = TaskDiscoveryOrchestrator(self.settings, db_path=self.db, stages=self.stages)
        job = await self.last.run("c", **kwargs)
        return [t.label for t in job.task_hierarchy.tasks]

    def runs(self) -> list[int]:
        return [s.runs for s in self.stages]

    def approve(self, task_id: str) -> None:
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE task_decisions SET status = 'approved' WHERE task_id = ?",
                         (task_id,))


@pytest.fixture()
def corpus(tmp_path: Path) -> Corpus:
    made = Corpus(tmp_path)
    made.extract("a")
    return made


async def test_a_second_run_on_the_same_inputs_runs_no_stage(corpus: Corpus) -> None:
    assert await corpus.discover() == ["a"]
    assert corpus.last.reused is False
    before = (corpus.dir / "discovery.json").read_bytes()

    assert await corpus.discover() == ["a"]

    assert corpus.runs() == [1, 1] and corpus.last.reused is True
    assert (corpus.dir / "discovery.json").read_bytes() == before


async def test_no_resume_runs_every_stage_again(corpus: Corpus) -> None:
    await corpus.discover()
    await corpus.discover(resume=False)
    assert corpus.runs() == [2, 2] and corpus.last.reused is False


async def test_a_new_extraction_or_decision_is_not_ignored(corpus: Corpus) -> None:
    await corpus.discover()
    corpus.extract("a", "b")
    assert await corpus.discover() == ["a", "b"] and corpus.runs() == [2, 2]

    corpus.approve("t-a")
    await corpus.discover()
    assert corpus.runs() == [3, 3]  # an approved task is an input: stages treat it as locked


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("change", ["extraction", "decision", "nothing"])
async def test_a_stopped_run_resumes_only_on_the_inputs_it_read(
    corpus: Corpus, tmp_path: Path, queued: bool, change: str
) -> None:
    await corpus.discover(resume=False)  # leaves a task to approve
    where = {"checkpoint_dir": tmp_path / "job" if queued else None}
    corpus.extract("old")
    corpus.stages[1].crash = True
    with pytest.raises(RuntimeError):
        await corpus.discover(**where)
    corpus.stages[1].crash = False
    if change == "extraction":
        corpus.extract("new")
    elif change == "decision":
        corpus.approve("t-a")

    got = await corpus.discover(**where)

    assert got == (["new"] if change == "extraction" else ["old"])
    assert corpus.stages[0].runs == (2 if change == "nothing" else 3)


@pytest.mark.parametrize("damage", ["review.db", "discovery.json", "task_tree.json", "edited"])
async def test_a_missing_or_edited_output_is_rebuilt(corpus: Corpus, damage: str) -> None:
    await corpus.discover()
    if damage == "edited":
        (corpus.dir / "discovery.json").write_text("{}", encoding="utf-8")
    else:
        (corpus.dir / damage).unlink()

    assert await corpus.discover() == ["a"]

    assert corpus.runs() == [2, 2]
    for name in ("review.db", "discovery.json", "task_tree.json"):
        assert (corpus.dir / name).exists()


async def test_a_run_that_could_not_write_review_db_is_not_called_finished(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    import folio_insights.persistence as persistence

    real = persistence.persist_discovery

    async def broken(*args) -> None:  # noqa: ANN002
        raise OSError("disk full")

    await corpus.discover()
    corpus.extract("b")
    monkeypatch.setattr(persistence, "persist_discovery", broken)
    with pytest.raises(RuntimeError, match=r"could not be saved to .*review\.db \(disk full\)"):
        await corpus.discover()
    stages = corpus.runs()
    monkeypatch.setattr(persistence, "persist_discovery", real)
    await corpus.discover()

    assert corpus.runs() == stages  # saving again costs no model call
    with sqlite3.connect(corpus.db) as conn:
        assert ("t-b",) in conn.execute("SELECT task_id FROM task_decisions").fetchall()


def test_the_command_says_when_it_reused_a_run(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    from click.testing import CliRunner

    from folio_insights.cli import cli

    corpus = Corpus(tmp_path)
    corpus.extract("a")
    monkeypatch.setenv("FOLIO_INSIGHTS_QUEUE_DB", str(tmp_path / "queue.sqlite3"))
    monkeypatch.setattr(TaskDiscoveryOrchestrator, "_build_stages", lambda self: corpus.stages)
    note = "Nothing changed since the last run"
    outputs = [CliRunner().invoke(cli, ["discover", "c", "--output", str(tmp_path), *extra])
               for extra in ([], [], ["--no-resume"])]
    assert [r.exit_code for r in outputs] == [0, 0, 0], outputs[0].output
    assert [note in r.output for r in outputs] == [False, True, False]


def test_the_threshold_options_reach_the_stages(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    from click.testing import CliRunner

    from folio_insights.cli import cli

    Corpus(tmp_path).extract("a")
    seen: dict[str, float] = {}

    async def fake_run(self, corpus_name, resume=True):  # noqa: ANN001, ANN202
        stages = {s.name: s for s in self._stages}
        seen["cluster"] = stages["content_clustering"]._distance_threshold
        seen["contradiction"] = stages["contradiction_detection"]._threshold
        raise FileNotFoundError("stop here")

    monkeypatch.setattr(TaskDiscoveryOrchestrator, "run", fake_run)
    args = ["discover", "c", "-o", str(tmp_path)]
    CliRunner().invoke(cli, [*args, "--cluster-threshold", "0.3", "--contradiction-threshold", "0.9"])
    assert seen == {"cluster": 0.3, "contradiction": 0.9}
    CliRunner().invoke(cli, args)
    assert seen == {"cluster": 0.5, "contradiction": 0.7}


async def test_another_threshold_is_another_run(corpus: Corpus) -> None:
    async def discover(**thresholds: float) -> list[int]:
        run = TaskDiscoveryOrchestrator(corpus.settings, db_path=corpus.db, stages=corpus.stages,
                                        **thresholds)
        await run.run("c")
        return corpus.runs()

    assert await corpus.discover() == ["a"]
    assert await discover(cluster_threshold=0.5) == [1, 1]  # the default: the same run
    assert await discover(cluster_threshold=0.3) == [2, 2]
    assert await discover(cluster_threshold=0.3) == [2, 2]
    assert await discover(contradiction_threshold=0.9) == [3, 3]
