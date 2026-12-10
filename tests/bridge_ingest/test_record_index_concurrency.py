"""Exercise record scans without opening a corpus or running a model."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from folio_insights.bridge_ingest.status import _record_index


class FakeShardStore:
    def __init__(self, shard_iri: str) -> None:
        self.shard_iri = shard_iri
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.enumerations = 0
        self.failure: Exception | None = None
        self.closed = False

    async def iter_shards(self) -> AsyncIterator[SimpleNamespace]:
        self.enumerations += 1
        self.started.set()
        await self.release.wait()
        if self.closed:
            raise RuntimeError("shard store closed during scan")
        if self.failure is not None:
            raise self.failure
        yield SimpleNamespace(shard_iri=self.shard_iri, elaborates=["target"])


class FakeContext:
    def __init__(
        self, root: Path, corpus: str, head: int, shards: FakeShardStore
    ) -> None:
        self.root = root
        self.corpus = corpus
        self.head = head
        self.shards = shards
        self.head_read = asyncio.Event()

    async def journal_head(self) -> int:
        self.head_read.set()
        return self.head


@asynccontextmanager
async def reading(ctx: FakeContext, *, close_shards: bool = False):
    async def read():
        try:
            return await _record_index(ctx)
        finally:
            if close_shards:
                ctx.shards.closed = True

    task = asyncio.create_task(read())
    try:
        # The reader continues from journal_head to its next await before this resumes.
        await asyncio.wait_for(ctx.head_read.wait(), timeout=2)
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def expected_index(shard_iri: str) -> tuple[dict, dict]:
    return (
        {shard_iri: {("target", "elaborates")}},
        {"target": {(shard_iri, "elaborated_by")}},
    )


async def test_overlapping_readers_enumerate_once(tmp_path):
    shards = FakeShardStore("shard")
    async with reading(FakeContext(tmp_path, "law", 1, shards)) as first:
        await asyncio.wait_for(shards.started.wait(), timeout=2)
        async with reading(FakeContext(tmp_path / ".", "law", 1, shards)) as second:
            shards.release.set()
            assert await first == await second == expected_index("shard")

    assert shards.enumerations == 1
    assert await _record_index(FakeContext(tmp_path, "law", 1, shards)) == expected_index("shard")
    assert shards.enumerations == 1


async def test_new_head_finishes_and_stays_cached_while_old_head_is_scanning(tmp_path):
    old_shards = FakeShardStore("old")
    new_shards = FakeShardStore("new")
    new_shards.release.set()
    newest = FakeContext(tmp_path, "law", 2, new_shards)

    async with reading(FakeContext(tmp_path, "law", 1, old_shards)) as first:
        await asyncio.wait_for(old_shards.started.wait(), timeout=2)
        try:
            assert await asyncio.wait_for(_record_index(newest), timeout=2) == expected_index("new")
            assert not first.done()
        finally:
            old_shards.release.set()
        assert await first == expected_index("old")

    assert await _record_index(newest) == expected_index("new")
    assert old_shards.enumerations == new_shards.enumerations == 1


@pytest.mark.parametrize("different_key", ["root", "corpus"])
async def test_other_corpus_key_progresses_independently(tmp_path, different_key):
    blocked_shards = FakeShardStore("blocked")
    ready_shards = FakeShardStore("ready")
    ready_shards.release.set()
    root = tmp_path / "other" if different_key == "root" else tmp_path
    corpus = "other" if different_key == "corpus" else "law"

    async with reading(FakeContext(tmp_path, "law", 1, blocked_shards)) as first:
        await asyncio.wait_for(blocked_shards.started.wait(), timeout=2)
        try:
            independent = FakeContext(root, corpus, 1, ready_shards)
            assert await asyncio.wait_for(_record_index(independent), timeout=2) == expected_index("ready")
            assert not first.done()
        finally:
            blocked_shards.release.set()
        assert await first == expected_index("blocked")


async def test_failed_scan_is_shared_and_can_be_retried(tmp_path):
    shards = FakeShardStore("shard")
    shards.failure = RuntimeError("scan failed")

    async with reading(FakeContext(tmp_path, "law", 1, shards)) as first:
        await asyncio.wait_for(shards.started.wait(), timeout=2)
        async with reading(FakeContext(tmp_path, "law", 1, shards)) as second:
            shards.release.set()
            for task in (first, second):
                with pytest.raises(RuntimeError, match="scan failed"):
                    await task

    assert shards.enumerations == 1
    shards.failure = None
    assert await _record_index(FakeContext(tmp_path, "law", 1, shards)) == expected_index("shard")
    assert shards.enumerations == 2


@pytest.mark.parametrize("cancel_first", [True, False])
async def test_cancelling_one_reader_leaves_scan_running(tmp_path, cancel_first):
    shards = FakeShardStore("shard")
    async with reading(FakeContext(tmp_path, "law", 1, shards), close_shards=True) as first:
        await asyncio.wait_for(shards.started.wait(), timeout=2)
        fallback_shards = FakeShardStore("shard")
        fallback_shards.release.set()
        async with reading(FakeContext(tmp_path, "law", 1, fallback_shards)) as second:
            cancelled, survivor = (first, second) if cancel_first else (second, first)
            try:
                cancelled.cancel()
                await asyncio.sleep(0)
                assert not survivor.done()
                assert not shards.closed
            finally:
                shards.release.set()
            assert await survivor == expected_index("shard")
            with pytest.raises(asyncio.CancelledError):
                await cancelled

    assert shards.enumerations == 1
    assert fallback_shards.enumerations == 0
