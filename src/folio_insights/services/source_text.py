"""Decode a text source: honour what it declares, then UTF-8, then Windows-1252.

A reader that assumes UTF-8 turns every curly quote and section sign of an older Word or
Outlook export into U+FFFD, and leaves a byte order mark in front of the first heading.
"""

from __future__ import annotations

import codecs
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),  # starts with the UTF-16 mark, so it goes first
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
_DECLARED = re.compile(rb"charset\s*=\s*[\"']?([A-Za-z0-9_.:-]+)", re.IGNORECASE)
_DECLARING = {".html", ".htm", ".eml"}
# English, French, German, or Spanish text has far fewer accented letters than this.
_MOST_ACCENTED = 0.3


class UnknownEncodingError(ValueError):
    """The bytes are not UTF-8 and do not read as Western text either."""


def read_source_text(path: Path) -> str:
    """The text of a source file. Raises UnknownEncodingError rather than return garbage."""
    raw = Path(path).read_bytes()
    for bom, encoding in _BOMS:
        if raw.startswith(bom):
            return _newlines(raw.decode(encoding, errors="replace"))
    try:
        return _newlines(raw.decode("utf-8"))
    except UnicodeDecodeError:
        pass
    declared = _DECLARED.search(raw[:4096]) if Path(path).suffix.lower() in _DECLARING else None
    if declared:
        name = declared[1].decode("ascii")
        # Browsers and mail readers take Latin-1 for its superset too: it holds the curly quotes.
        name = "cp1252" if name.lower() in {"iso-8859-1", "latin1", "us-ascii"} else name
        try:
            return _newlines(raw.decode(name))
        except (LookupError, UnicodeDecodeError):
            logger.warning("%s declares %s but is not in it", path, name)

    damaged = raw.decode("utf-8", errors="replace")
    lost = damaged.count("\ufffd")
    if sum(c > "\x7f" for c in damaged) - lost > lost:  # UTF-8 with a few bad bytes
        logger.warning("%s has %d bad bytes", path, lost)
        return _newlines(damaged)
    try:
        text = raw.decode("cp1252")
    except UnicodeDecodeError:
        raise UnknownEncodingError(f"unknown text encoding: {Path(path).name}") from None
    letters = sum(c.isalpha() for c in text)
    accented = sum(c.isalpha() and c > "\x7f" for c in text)
    if "\0" in text or accented > max(1, letters * _MOST_ACCENTED):
        raise UnknownEncodingError(f"unknown text encoding: {Path(path).name}")
    logger.info("%s is not UTF-8; read as Windows-1252", path)
    return _newlines(text)


def _newlines(text: str) -> str:
    """As ``open()`` in text mode gives them; offsets in stored units count on it."""
    return text.replace("\r\n", "\n").replace("\r", "\n")
