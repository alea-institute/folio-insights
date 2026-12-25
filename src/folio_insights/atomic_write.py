"""Replace a file only once its new content is complete and on disk."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any


@contextmanager
def replacing(path: Path, *, binary: bool = False) -> Iterator[IO[Any]]:
    """Open a sibling temporary file, then rename it over ``path`` when the block succeeds.

    A reader, or a run after a crash, sees the old content or the new, never a part. The file
    gets ordinary permissions; ``tempfile`` would make it private to this user.
    """
    path = Path(path)
    # Not derived from the target's name: a name near the 255-byte limit leaves no room for more.
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "xb" if binary else "x", encoding=None if binary else "utf-8") as handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
