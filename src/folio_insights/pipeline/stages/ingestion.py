"""Multi-format ingestion stage.

Walks a source directory, detects file formats, and delegates to the
appropriate bridge adapter for text extraction + structural elements.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path
from typing import Any

import httpx

from folio_insights.config import Settings, get_settings
from folio_insights.models.corpus import CorpusDocument
from folio_insights.pipeline.carry_forward import (
    CARRIED,
    EVIDENCE,
    REPROCESS,
    UNCHANGED,
    PreviousExtraction,
)
from folio_insights.pipeline.stages.base import InsightsJob, InsightsPipelineStage
from folio_insights.services.bridge.ingestion_bridge import IngestionBridge
from folio_insights.services.bridge.mapper_bridge import MapperBridge
from folio_insights.services.corpus_registry import CorpusRegistry
from folio_insights.services.source_text import read_source_text

logger = logging.getLogger(__name__)

# Extensions handled by folio-enrich's ingestion registry
_BRIDGE_EXTENSIONS: set[str] = {
    ".md", ".txt", ".docx", ".doc", ".pdf",
    ".html", ".htm", ".rtf", ".eml", ".msg",
}

# Extensions handled by folio-mapper's file parser
_TABULAR_EXTENSIONS: set[str] = {".csv", ".xlsx", ".tsv"}

# Extensions with custom handling
_XML_EXTENSIONS: set[str] = {".xml"}
_WPD_EXTENSIONS: set[str] = {".wpd"}

# All supported extensions
SUPPORTED_EXTENSIONS: set[str] = (
    _BRIDGE_EXTENSIONS | _TABULAR_EXTENSIONS | _XML_EXTENSIONS | _WPD_EXTENSIONS
)

# Extension -> format name for corpus document records
_FORMAT_NAMES: dict[str, str] = {
    ".md": "markdown", ".txt": "plain_text", ".docx": "word", ".doc": "word",
    ".pdf": "pdf", ".html": "html", ".htm": "html", ".rtf": "rtf",
    ".eml": "email", ".msg": "email", ".csv": "csv", ".xlsx": "excel",
    ".tsv": "tsv", ".xml": "xml", ".wpd": "wordperfect",
}


def _parse_markdown_elements(raw_content: str) -> list[dict[str, Any]]:
    """Parse raw markdown to extract headings and paragraphs as elements.

    folio-enrich's MarkdownIngestor strips heading markers without
    returning structured elements. This function reads the raw markdown
    to produce elements with heading levels for the structure parser.
    """
    import re

    elements: list[dict[str, Any]] = []
    lines = raw_content.split("\n")
    current_block: list[str] = []
    in_list = False

    def _flush_block() -> None:
        """Flush accumulated paragraph/list lines as elements."""
        if not current_block:
            return
        text = "\n".join(current_block).strip()
        if text:
            elem_type = "list_item" if in_list else "paragraph"
            elements.append({
                "text": text,
                "element_type": elem_type,
                "section_path": [],
                "page": None,
                "level": None,
            })
        current_block.clear()

    code_until = -1  # the line that closes the current code block
    for number, line in enumerate(lines):
        stripped = line.strip()

        # Code block: a "#" in it is a comment, not a heading. An unclosed fence is plain text,
        # so it cannot hide the headings after it.
        if number < code_until:
            current_block.append(line.rstrip())
            continue
        if number == code_until:
            _flush_block()
            continue
        fence = re.match(r"^(`{3,}|~{3,})[^`]*$", stripped)
        if fence:
            closing = re.compile(rf"^{fence[1][0]}{{{len(fence[1])},}}$")
            end = next((i for i in range(number + 1, len(lines))
                        if closing.match(lines[i].strip())), None)
            if end is not None:
                _flush_block()
                in_list = False
                code_until = end
                continue

        # Heading detection
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading_match:
            _flush_block()
            in_list = False
            level = len(heading_match.group(1))
            # "## Title ##" is the closed form; the marks are no part of the title.
            heading_text = re.sub(r"\s+#+$", "", heading_match.group(2).strip())
            elements.append({
                "text": heading_text,
                "element_type": "heading",
                "section_path": [],
                "page": None,
                "level": level,
            })
            continue

        # The other form: a line of text with a line of "=" (level 1) or "-" (level 2) under it.
        # Under several lines, or none, such a line is a rule and not a heading. So it is under a
        # quotation, a "1)" item, or a comment, whose text must stay text.
        if (re.match(r"^(=+|-{2,})$", stripped) and len(current_block) == 1 and not in_list
                and not re.match(r">|\d+\)\s|<!--", current_block[0])):
            elements.append({
                "text": current_block.pop(),
                "element_type": "heading",
                "section_path": [],
                "page": None,
                "level": 1 if stripped[0] == "=" else 2,
            })
            continue

        # List item detection
        list_match = re.match(r"^[\s]*[-*+]\s+(.+)$", stripped) or re.match(
            r"^[\s]*\d+\.\s+(.+)$", stripped
        )
        if list_match:
            if not in_list:
                _flush_block()
                in_list = True
            elements.append({
                "text": list_match.group(1).strip(),
                "element_type": "list_item",
                "section_path": [],
                "page": None,
                "level": None,
            })
            continue

        # Empty line = paragraph break
        if not stripped:
            _flush_block()
            in_list = False
            continue

        # Regular text: straight after a list item, it is that item's next line.
        if in_list:
            elements[-1]["text"] += "\n" + stripped
            continue
        current_block.append(stripped)

    _flush_block()
    return elements


def _parse_plaintext_elements(raw_content: str) -> list[dict[str, Any]]:
    """Parse plain text into paragraph elements (split on blank lines)."""
    elements: list[dict[str, Any]] = []
    for para in raw_content.split("\n\n"):
        text = para.strip()
        if text:
            elements.append({
                "text": text,
                "element_type": "paragraph",
                "section_path": [],
                "page": None,
                "level": None,
            })
    return elements


def _compute_hash(file_path: Path) -> str:
    """Compute SHA-256 hash of file contents."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(8192):
            h.update(chunk)
    return h.hexdigest()


# Elements that hold their own block of text, in the vocabularies legal XML uses. Any other
# element inside running text (a citation, emphasis, a defined term) is part of the sentence.
_XML_BLOCKS = frozenset(
    "article blockquote body caption chapter clause content dd div dl dt entry footnote h1 h2 h3 "
    "h4 h5 h6 head heading item li list note ol p para paragraph part quote row sec section "
    "subclause subparagraph subsection table tbody td text th thead title tr ul".split()
)
_XML_BREAKS = frozenset({"br", "lb", "pb", "tab"})


def _is_prose(node: Any) -> bool:
    """True if the element's text runs through its child elements, as in ``In <i>Roe</i>, we``."""
    from lxml import etree

    if any(isinstance(d.tag, str) and etree.QName(d.tag).localname.lower() in _XML_BLOCKS
           for d in node.iterdescendants()):
        return False
    if any(child.tail and child.tail.strip() for child in node):
        return True
    # "See <cite>Roe</cite>" runs on; "Label<value>12</value>" does not.
    lead = node.text or ""
    return len(node) > 0 and bool(lead.strip()) and lead.rstrip(" ([\u201c\"\u2018'\u2014") != lead


def _prose(node: Any) -> str:
    """The element's text without its tags, comments, and line wrapping."""
    from lxml import etree

    parts = [node.text or ""]
    for child in node:
        if isinstance(child.tag, str):
            parts.append(" " if etree.QName(child.tag).localname.lower() in _XML_BREAKS
                         else _prose(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _ingest_xml(file_path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Ingest an XML file using lxml, preserving element hierarchy."""
    from lxml import etree

    tree = etree.parse(str(file_path))
    root = tree.getroot()

    elements: list[dict[str, Any]] = []
    texts: list[str] = []

    def _walk(node, path: list[str], depth: int = 0) -> None:
        tag = etree.QName(node.tag).localname if isinstance(node.tag, str) else str(node.tag)
        current_path = path + [tag]

        if _is_prose(node):
            text = " ".join(_prose(node).split())
            texts.append(text)
            elements.append({
                "text": text,
                "element_type": "paragraph",
                "section_path": list(current_path),
                "page": None,
                "level": depth,
            })
            return

        # Extract text from this node
        if node.text and node.text.strip():
            text = node.text.strip()
            texts.append(text)
            elements.append({
                "text": text,
                "element_type": "paragraph",
                "section_path": list(current_path),
                "page": None,
                "level": depth,
            })

        for child in node:
            if isinstance(child.tag, str):  # a comment or an instruction is not text
                _walk(child, current_path, depth + 1)

            # Tail text (text after a child element)
            if child.tail and child.tail.strip():
                tail_text = child.tail.strip()
                texts.append(tail_text)
                elements.append({
                    "text": tail_text,
                    "element_type": "paragraph",
                    "section_path": list(current_path),
                    "page": None,
                    "level": depth,
                })

    _walk(root, [])
    full_text = "\n\n".join(texts)
    return full_text, elements


async def _ingest_wpd(file_path: Path, doctor_url: str) -> tuple[str, list[dict[str, Any]]]:
    """Ingest a WordPerfect file via the Doctor microservice.

    Converts WPD to HTML, then parses the HTML via the ingestion bridge.
    """
    url = f"{doctor_url.rstrip('/')}/api/v1/convert/wpd/to/html/"
    async with httpx.AsyncClient(timeout=60.0) as client:
        with open(file_path, "rb") as f:
            resp = await client.post(url, files={"file": (file_path.name, f)})
        resp.raise_for_status()

    html_content = resp.text

    # Write temp HTML and ingest via bridge
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".html", mode="w", delete=False) as tmp:
        tmp.write(html_content)
        tmp_path = Path(tmp.name)

    try:
        bridge = IngestionBridge()
        return bridge.detect_and_ingest(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def source_files(source_dir: Path, output_root: Path) -> list[Path]:
    """The files a run reads: supported formats under ``source_dir``, less a nested output."""
    return sorted(
        f for f in source_dir.rglob("*")
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
        and not (
            output_root.is_relative_to(source_dir)
            and output_root != source_dir
            and f.is_relative_to(output_root)
        )
    )


def _name(file_path: Path, source_dir: Path) -> str:
    """The source's name inside its folder. A name that is not UTF-8 is escaped: the output
    is, and one such name must not lose the whole run."""
    name = file_path.relative_to(source_dir).as_posix()
    return name.encode("utf-8", "backslashreplace").decode("utf-8")


class IngestionStage(InsightsPipelineStage):
    """Walk source directory and ingest all supported file formats."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    @property
    def name(self) -> str:
        return "ingestion"

    async def execute(self, job: InsightsJob) -> InsightsJob:
        """Ingest files from job.source_dir.

        For each supported file:
        1. Check corpus_registry -- carry its units forward if already processed
        2. Route to the appropriate ingestor
        3. Create CorpusDocument and store ingested data in job.metadata
        """
        settings = self.settings or get_settings()
        source_dir = Path(job.source_dir).resolve()
        output_root = settings.output_dir.resolve()

        if not source_dir.exists():
            raise FileNotFoundError(f"Source directory not found: {source_dir}")

        # Load existing registry from corpus output dir so re-runs skip already-processed files
        corpus_dir = (output_root / job.corpus_name).resolve()
        if not corpus_dir.is_relative_to(output_root):
            raise ValueError("Corpus path is outside the output directory")
        registry = CorpusRegistry.load(corpus_dir, job.corpus_name)

        # Collect all supported files
        all_files = source_files(source_dir, output_root)

        # Validate paths before registry hashing, ingestion reads or copying.
        source_paths: dict[Path, Path] = {}
        for file_path in all_files:
            resolved = file_path.resolve()
            if not resolved.is_relative_to(source_dir):
                raise ValueError("Input source path is outside the source directory")
            if resolved.is_relative_to(output_root):
                source_paths[file_path] = resolved
                continue
            sources_dir = (corpus_dir / "sources").resolve()
            if not sources_dir.is_relative_to(corpus_dir):
                raise ValueError("Sources path is outside the corpus directory")
            destination = (sources_dir / file_path.relative_to(source_dir)).resolve()
            if not destination.is_relative_to(sources_dir):
                raise ValueError("Source destination is outside the sources directory")
            source_paths[file_path] = destination

        # Hash original inputs while looking up their recorded output-relative paths.
        keys = {f: source_paths[f].relative_to(output_root).as_posix() for f in all_files}
        previous = (
            None if job.metadata.pop(REPROCESS, False)
            else PreviousExtraction.load(corpus_dir, atomic=settings.atomic_extraction)
        )
        carried = set() if previous is None else previous.reusable(
            keys[f] for f in all_files
            if not registry.needs_processing(f, recorded_path=keys[f])
        )
        new_files = [f for f in all_files if keys[f] not in carried]

        if carried:
            job.documents.extend(
                d for d in registry.manifest.documents if d.file_path in carried
            )
            units = [u for u in previous.units if u.source_file in carried]
            if not new_files and len(job.documents) == len(registry.manifest.documents):
                logger.info("No source changed in %s", source_dir)
                job.units = units
                job.metadata["ingested"] = {}
                job.metadata[UNCHANGED] = True
                return job
            job.metadata[CARRIED] = [u.model_dump(mode="json") for u in units]
            job.metadata[EVIDENCE] = {"summary": previous.summary}

        if not new_files:
            logger.info("No new files to process in %s", source_dir)
            job.metadata.setdefault("ingested", {})
            return job

        logger.info(
            "Ingesting %d new files (%d total found) from %s",
            len(new_files), len(all_files), source_dir,
        )

        # The multi-format IngestionBridge still needs a folio-enrich checkout
        # (docs/bridge-retirement-2026-10-09.md). Build it only when a new file needs it,
        # so tabular (.csv/.tsv/.xlsx) and .xml corpora ingest without that checkout.
        # When it IS needed and unavailable, construction raises before any file is
        # processed, exactly as before.
        ingestion_bridge = (
            IngestionBridge()
            if any(f.suffix.lower() in _BRIDGE_EXTENSIONS for f in new_files)
            else None
        )
        mapper_bridge = MapperBridge()
        ingested: dict[str, dict[str, Any]] = job.metadata.get("ingested", {})
        # Sources that gave no text, and why. They stay out of the manifest, so the next run
        # tries them again.
        failed: dict[str, str] = {}

        for file_path in new_files:
            ext = file_path.suffix.lower()
            format_name = _FORMAT_NAMES.get(ext, "unknown")

            # Copy errors fail the job rather than being swallowed as format errors.
            source_path = source_paths[file_path]
            if not file_path.resolve().is_relative_to(output_root):
                source_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file_path, source_path)
            file_key = source_path.relative_to(output_root).as_posix()

            try:
                if ext in _BRIDGE_EXTENSIONS:
                    text, elements = ingestion_bridge.detect_and_ingest(file_path)

                    # Supplement with local element parsing if the bridge returned no
                    # structural elements (the markdown and Word ingestors return text only).
                    if not elements:
                        if ext == ".md":
                            # Markdown is text on disk: re-read it to recover heading levels.
                            elements = _parse_markdown_elements(read_source_text(file_path))
                        else:
                            # Use the text the bridge extracted, never the raw file: a binary
                            # container (.docx is a ZIP, .pdf) read as text yields container
                            # bytes that flow on as one giant garbage "paragraph".
                            elements = _parse_plaintext_elements(text)

                elif ext in _TABULAR_EXTENSIONS:
                    items = mapper_bridge.parse_tabular(file_path)
                    text = "\n".join(item.get("text", "") for item in items)
                    elements = [
                        {
                            "text": item.get("text", ""),
                            "element_type": "paragraph",
                            "section_path": [],
                            "page": None,
                            "level": None,
                        }
                        for item in items
                    ]

                elif ext in _XML_EXTENSIONS:
                    text, elements = _ingest_xml(file_path)

                elif ext in _WPD_EXTENSIONS:
                    if settings.doctor_url:
                        text, elements = await _ingest_wpd(
                            file_path, settings.doctor_url
                        )
                    else:
                        logger.warning(
                            "Skipping WPD file %s: DOCTOR_URL not configured",
                            file_path,
                        )
                        failed[_name(file_path, source_dir)] = "WPD files need DOCTOR_URL, which is not set"
                        continue
                else:
                    logger.warning("Skipping unsupported file: %s", file_path)
                    continue

                if not text.strip():
                    logger.warning("No text could be read from %s, skipping", file_path)
                    failed[_name(file_path, source_dir)] = "no text could be read"
                    continue

                # Store ingested data
                ingested[file_key] = {
                    "text": text,
                    "elements": elements,
                }

                # Create CorpusDocument and mark processed
                content_hash = _compute_hash(file_path)
                doc = CorpusDocument(
                    file_path=file_key,
                    content_hash=content_hash,
                    format=format_name,
                    unit_count=0,
                )
                job.documents.append(doc)
                registry.mark_processed(file_path, format_name)

                logger.info("Ingested: %s (%s, %d chars)", file_path.name, format_name, len(text))

            except Exception as exc:
                logger.exception("Failed to ingest %s, skipping", file_path)
                failed[_name(file_path, source_dir)] = f"could not be read ({type(exc).__name__})"

        job.metadata["ingested"] = ingested
        if failed:
            job.metadata["failed_sources"] = failed
        job.metadata.setdefault("lineage", [])
        job.metadata["lineage"].append({
            "stage": "ingestion",
            "action": "ingest_directory",
            "detail": f"{len(new_files)} files ingested from {source_dir}",
        })

        return job
