"""Bridge adapter for folio-enrich's ingestion registry.

Wraps format detection and multi-format ingestion to extract text +
structural elements from source files.

KEPT on the sys.path bridge (2026-10-09 retirement review,
``docs/bridge-retirement-2026-10-09.md``) because it needs folio-enrich's whole
multi-format ingestion registry (``app.services.ingestion.registry`` plus its
per-format ingestors and ``app.models.document``) and their format libraries
(pypdf, beautifulsoup4, striprtf, olefile, python-docx). Vendoring it is a
separate, larger task; until then this is the one seam that still requires a
folio-enrich checkout at ``settings.folio_enrich_path``. Construction fails
fast with :class:`IngestionBridgeUnavailableError` (a ``FileNotFoundError``)
naming the fix when the checkout is absent.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from folio_insights.services.bridge.folio_bridge import _ensure_folio_enrich_path
from folio_insights.services.source_text import read_source_text

logger = logging.getLogger(__name__)

# Extension -> folio-enrich DocumentFormat value
_EXT_MAP: dict[str, str] = {
    ".txt": "plain_text",
    ".md": "markdown",
    ".html": "html",
    ".htm": "html",
    ".pdf": "pdf",
    ".docx": "word",
    ".doc": "word",
    ".rtf": "rtf",
    ".eml": "email",
    ".msg": "email",
}


class IngestionBridgeUnavailableError(FileNotFoundError):
    """The folio-enrich checkout the ingestion bridge imports is missing."""


class IngestionBridge:
    """Wraps folio-enrich's ingestion registry for multi-format file ingestion."""

    def __init__(self) -> None:
        try:
            _ensure_folio_enrich_path()
        except FileNotFoundError as exc:
            raise IngestionBridgeUnavailableError(
                "IngestionBridge cannot start: it imports folio-enrich's multi-format "
                "ingestion registry from a sibling checkout, and none was found.\n"
                f"{exc}\n\n"
                "Fix: clone folio-enrich and point FOLIO_INSIGHTS_FOLIO_ENRICH_PATH at its "
                "backend/ directory. A corpus whose new files are only .csv/.tsv/.xlsx/.xml "
                "never constructs this bridge; .md/.txt/.docx/.doc/.pdf/.html/.htm/.rtf/"
                ".eml/.msg (and .wpd, converted to HTML) need it."
            ) from exc

    def detect_and_ingest(
        self, file_path: Path
    ) -> tuple[str, list[dict[str, Any]]]:
        """Detect format from extension and ingest a file.

        Returns a tuple of (extracted_text, list_of_element_dicts).
        Each element dict has keys: text, element_type, section_path, page, level.

        Raises FileNotFoundError if the file does not exist.
        Raises ValueError for unsupported formats.
        """
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"Source file not found: {file_path}")

        ext = file_path.suffix.lower()
        fmt_value = _EXT_MAP.get(ext)
        if fmt_value is None:
            raise ValueError(f"Unsupported format for ingestion bridge: {ext}")

        # Ensure folio-enrich path is set before importing its modules
        import sys as _sys
        enrich_path = _ensure_folio_enrich_path()
        if enrich_path not in _sys.path:
            _sys.path.insert(0, enrich_path)

        try:
            from app.models.document import DocumentFormat, DocumentInput
            from app.services.ingestion.registry import ingest_with_elements

            doc_format = DocumentFormat(fmt_value)

            # Read file content
            if doc_format in (DocumentFormat.PDF, DocumentFormat.WORD):
                import base64
                raw_bytes = file_path.read_bytes()
                content = base64.b64encode(raw_bytes).decode("ascii")
            else:
                content = read_source_text(file_path)

            doc_input = DocumentInput(
                content=content,
                format=doc_format,
                filename=file_path.name,
            )

            text, elements = ingest_with_elements(doc_input)

            # Convert TextElement pydantic models to plain dicts
            element_dicts = []
            for elem in elements:
                element_dicts.append({
                    "text": elem.text,
                    "element_type": elem.element_type,
                    "section_path": list(elem.section_path),
                    "page": elem.page,
                    "level": elem.level,
                })

            return text, element_dicts

        except Exception:
            logger.exception("Failed to ingest file: %s", file_path)
            raise
