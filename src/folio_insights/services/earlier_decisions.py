"""Find the decision a reviewer made on an earlier wording of a unit.

A unit's ID follows from its text. When the source changes the text, the unit comes back as a new
one, unreviewed, and the old decision names a unit that is gone. Such a decision never applies to
the new text by itself; the reviewer sees it beside the unit and decides again.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from heapq import nlargest
from typing import Any

#: How much of two wordings must agree, word by word, to be versions of one unit.
MIN_SIMILARITY = 0.6

# A unit is compared with few old texts, found by its rarest words and word pairs, so that the
# time grows with the corpus and not with its square.
_TERMS_LOOKED_UP = 8
_TEXTS_PER_TERM = 50
_TEXTS_COMPARED = 5

#: The columns :func:`earlier_decisions` reads.
DECISIONS_SQL = (
    "SELECT unit_id, status, original_text, edited_text, reviewer_note, reviewed_at "
    "FROM review_decisions WHERE corpus_name = ? AND status != 'unreviewed' ORDER BY id")


def _words(text: str | None) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def _terms(words: list[str]) -> set[str]:
    return {*words, *(f"{a} {b}" for a, b in zip(words, words[1:]))}


def decisions_on_gone_units(
    units: Iterable[Mapping[str, Any]], decisions: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The decisions whose unit the corpus no longer has."""
    present = {u["id"] for u in units}
    return [dict(d) for d in decisions if d["unit_id"] not in present]


def earlier_decisions(
    units: Iterable[Mapping[str, Any]], gone: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Unit ID -> the decision on its most similar earlier wording, for units that have one.

    ``gone`` comes from :func:`decisions_on_gone_units`. The old text and a reviewer's edit of it
    both count as wordings: the new source may have taken up the edit.
    """
    wordings = [(d, words) for d in gone for words in
                (_words(d["original_text"]), _words(d["edited_text"])) if words]
    found_in: dict[str, list[int]] = defaultdict(list)
    for index, (_decision, words) in enumerate(wordings):
        for term in _terms(words):
            found_in[term].append(index)

    result: dict[str, dict[str, Any]] = {}
    for unit in units if wordings else ():
        words = _words(unit.get("text"))
        known = sorted((t for t in _terms(words) if t in found_in),
                       key=lambda t: (len(found_in[t]), t))
        votes: dict[int, float] = defaultdict(float)
        for term in known[:_TERMS_LOOKED_UP]:
            for index in found_in[term][:_TEXTS_PER_TERM]:
                votes[index] += 1 / len(found_in[term])
        best = MIN_SIMILARITY
        for index in nlargest(_TEXTS_COMPARED, votes, key=votes.__getitem__):
            decision, old = wordings[index]
            score = SequenceMatcher(None, old, words, autojunk=False).ratio()
            if score > best or (score == best and unit["id"] not in result):
                best, result[unit["id"]] = score, {
                    "text": decision["original_text"] or "",
                    "status": decision["status"],
                    "edited_text": decision["edited_text"],
                    "note": decision["reviewer_note"] or "",
                    "reviewed_at": decision["reviewed_at"],
                }
    return result
