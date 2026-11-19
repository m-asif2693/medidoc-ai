"""The Pydantic -> Structured Outputs strict-schema conversion."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, Field

from app.chat import _GroundedAnswer
from app.llm import response_format, strict_json_schema
from app.models import ExtractedLabReport


def _nodes(node: Any) -> Iterator[dict]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _nodes(item)


def _assert_strict(schema: dict) -> None:
    for node in _nodes(schema):
        assert "default" not in node
        assert "format" not in node
        if "$ref" in node:
            assert len(node) == 1, f"$ref with siblings: {node}"
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node.get("properties", {}))


def test_lab_report_schema_is_strict():
    schema = strict_json_schema(ExtractedLabReport)
    _assert_strict(schema)
    # optional fields are expressed as unions with null, and all are required
    assert schema["required"] == ["report_date", "tests"]
    assert {"type": "null"} in schema["properties"]["report_date"]["anyOf"]
    result = schema["$defs"]["ExtractedLabResult"]
    assert result["properties"]["flag"]["enum"] == ["H", "L", "normal"]
    # no LOINC code and no patient identifier are requested from the model
    assert "loinc_code" not in result["properties"]
    assert "patient_ref" not in schema["properties"]


def test_answer_schema_is_strict():
    _assert_strict(strict_json_schema(_GroundedAnswer))


def test_ref_with_sibling_keywords_is_inlined():
    class Inner(BaseModel):
        x: int

    class Outer(BaseModel):
        inner: Inner = Field(description="described reference")

    schema = strict_json_schema(Outer)
    _assert_strict(schema)
    inner = schema["properties"]["inner"]
    # either inlined, or Pydantic emitted a bare $ref -- never $ref + description
    if "$ref" not in inner:
        assert inner["type"] == "object"
        assert inner["properties"]["x"]["type"] == "integer"


def test_response_format_envelope():
    fmt = response_format(ExtractedLabReport, "lab_report")
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["name"] == "lab_report"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"]["type"] == "object"
