"""Structured extraction with a mocked OpenAI client."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app.extraction import ExtractionError, extract_lab_report
from app.models import ExtractedLabResult
from tests.helpers import chat_completion

HEMOGLOBIN = {
    "test_name": "Hemoglobin",
    "value": 11.2,
    "unit": "g/dL",
    "reference_range": "12.0-16.0",
    "flag": "L",
}
VALID = {"report_date": "2025-09-15", "tests": [HEMOGLOBIN]}


def _run(client):
    return extract_lab_report(client, model="gpt-4o-mini", document_text="<ocr text>")


def test_valid_output_on_first_attempt(mock_openai):
    mock_openai.chat.completions.create.return_value = chat_completion(json.dumps(VALID))

    report = _run(mock_openai)

    assert report.report_date == date(2025, 9, 15)
    assert report.tests[0].value == 11.2
    assert mock_openai.chat.completions.create.call_count == 1
    kwargs = mock_openai.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "gpt-4o-mini"
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"]["type"] == "json_schema"
    assert kwargs["response_format"]["json_schema"]["strict"] is True


def test_retries_once_with_validation_errors_fed_back(mock_openai):
    bad = {**VALID, "report_date": "15/09/2025"}  # schema-valid string, not a real ISO date
    mock_openai.chat.completions.create.side_effect = [
        chat_completion(json.dumps(bad)),
        chat_completion(json.dumps(VALID)),
    ]

    report = _run(mock_openai)

    assert report.report_date == date(2025, 9, 15)
    assert mock_openai.chat.completions.create.call_count == 2
    retry_messages = mock_openai.chat.completions.create.call_args_list[1].kwargs["messages"]
    # the model sees its own previous answer...
    assert retry_messages[-2] == {"role": "assistant", "content": json.dumps(bad)}
    # ...and exactly what was wrong with it
    feedback = retry_messages[-1]
    assert feedback["role"] == "user"
    assert "failed validation" in feedback["content"]
    assert "report_date" in feedback["content"]


def test_semantic_contradiction_triggers_retry(mock_openai):
    # Potassium 3.1 with range 3.5-5.1 flagged "H": schema-valid, semantically impossible.
    contradictory = {
        "report_date": None,
        "tests": [
            {
                "test_name": "Potassium",
                "value": 3.1,
                "unit": "mmol/L",
                "reference_range": "3.5-5.1",
                "flag": "H",
            }
        ],
    }
    fixed = {"report_date": None, "tests": [{**contradictory["tests"][0], "flag": "L"}]}
    mock_openai.chat.completions.create.side_effect = [
        chat_completion(json.dumps(contradictory)),
        chat_completion(json.dumps(fixed)),
    ]

    report = _run(mock_openai)

    assert report.tests[0].flag == "L"
    feedback = mock_openai.chat.completions.create.call_args_list[1].kwargs["messages"][-1]
    assert "tests.0" in feedback["content"]
    assert "contradicts" in feedback["content"]


def test_gives_up_after_second_invalid_output(mock_openai):
    mock_openai.chat.completions.create.return_value = chat_completion("{not json")
    with pytest.raises(ExtractionError, match="after 2 attempts"):
        _run(mock_openai)
    assert mock_openai.chat.completions.create.call_count == 2


def test_refusal_raises_without_retry(mock_openai):
    mock_openai.chat.completions.create.return_value = chat_completion(
        None, refusal="I can't help with that."
    )
    with pytest.raises(ExtractionError, match="refused"):
        _run(mock_openai)
    assert mock_openai.chat.completions.create.call_count == 1


def test_truncated_output_raises(mock_openai):
    mock_openai.chat.completions.create.return_value = chat_completion(
        '{"report_date": null, "tests": [', finish_reason="length"
    )
    with pytest.raises(ExtractionError, match="truncated"):
        _run(mock_openai)


def test_future_report_date_is_rejected(mock_openai):
    future = (date.today() + timedelta(days=30)).isoformat()
    mock_openai.chat.completions.create.return_value = chat_completion(
        json.dumps({**VALID, "report_date": future})
    )
    with pytest.raises(ExtractionError):
        _run(mock_openai)


# --- field-level validators -------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("13.5", 13.5),
        ("1,200", 1200.0),
        ("34,1", 34.1),  # decimal comma, seen in real OCR output
        (" 7 ", 7.0),
        ("<0.5", "<0.5"),
        ("Negative", "Negative"),
        ("", None),
        (4, 4.0),
    ],
)
def test_value_coercion(raw, expected):
    result = ExtractedLabResult(
        test_name="X", value=raw, unit=None, reference_range=None, flag="normal"
    )
    assert result.value == expected


@pytest.mark.parametrize(("raw", "expected"), [("HIGH", "H"), ("low", "L"), ("N", "normal")])
def test_flag_synonyms_normalised(raw, expected):
    result = ExtractedLabResult(test_name="X", value=1.0, unit=None, reference_range=None, flag=raw)
    assert result.flag == expected


def test_blank_test_name_rejected():
    with pytest.raises(ValidationError):
        ExtractedLabResult(test_name="   ", value=1.0, unit=None, reference_range=None, flag="H")
