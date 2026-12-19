"""Physical line framing for bridge proposition exports."""

import json
from typing import Any

import pytest

from folio_insights.bridge_ingest.errors import InvalidRecord
from folio_insights.bridge_ingest.record import load_record
from tests.bridge_ingest.conftest import make_record, proposition

SPAN = "First line.\u2028Second line.\u2029Next paragraph."


@pytest.fixture
def record_data() -> dict[str, Any]:
    return make_record(proposition("p1", SPAN)).model_dump(mode="json")


def _export_lines(record_data: dict[str, Any]) -> list[str]:
    header = dict(record_data)
    propositions = header.pop("propositions")
    return [
        json.dumps({"record_type": "proposition_document", **header}, ensure_ascii=False),
        json.dumps({"record_type": "proposition", **propositions[0]}, ensure_ascii=False),
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_ndjson_preserves_unicode_separators(record_data: dict[str, Any], newline: str) -> None:
    header, row = _export_lines(record_data)
    ndjson = newline.join((header, " \t", row, ""))

    loaded = load_record(ndjson.encode("utf-8"))
    equivalent = load_record(json.dumps(record_data), ndjson=False)

    assert loaded.record.propositions[0].text == SPAN
    assert loaded.sha256 == equivalent.sha256


def test_malformed_ndjson_reports_physical_line(record_data: dict[str, Any]) -> None:
    header, row = _export_lines(record_data)
    ndjson = "\r\n".join((header, row, "", '{"record_type":'))

    with pytest.raises(InvalidRecord, match=r"^NDJSON line 4 is not valid JSON$"):
        load_record(ndjson, ndjson=True)
