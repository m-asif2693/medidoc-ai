"""Grounded answering + citation verification with a mocked OpenAI client."""

from __future__ import annotations

import json
from uuid import UUID

from app.chat import NOT_FOUND_ANSWER, answer_question, build_user_prompt
from app.repository import RetrievedChunk
from tests.helpers import chat_completion

DOC = UUID("11111111-2222-4333-8444-555555555555")
CHUNKS = [
    RetrievedChunk(
        chunk_id=10,
        document_id=DOC,
        filename="sample-01-cbc-metabolic.pdf",
        page=1,
        chunk_index=0,
        content=(
            "COMPLETE BLOOD COUNT\nHemoglobin 11.2 L g/dL 12.0-16.0\nPlatelets 245 x10^3/uL 150-400"
        ),
    ),
    RetrievedChunk(
        chunk_id=11,
        document_id=DOC,
        filename="sample-01-cbc-metabolic.pdf",
        page=3,
        chunk_index=4,
        content="Comments\nRecommend repeat basic metabolic panel in 1 week.",
    ),
]
QUESTION = "What was the hemoglobin value?"


def _answer(mock_openai, payload: dict):
    mock_openai.chat.completions.create.return_value = chat_completion(json.dumps(payload))
    return answer_question(mock_openai, model="gpt-4o-mini", question=QUESTION, chunks=CHUNKS)


def test_answer_with_verified_citation(mock_openai):
    response = _answer(
        mock_openai,
        {
            "found": True,
            "answer": "Hemoglobin was 11.2 g/dL, flagged low (reference 12.0-16.0).",
            "citations": [{"source": 1, "quote": "Hemoglobin 11.2 L g/dL"}],
        },
    )
    assert response.found
    assert response.answer.startswith("Hemoglobin was 11.2")
    [citation] = response.citations
    assert citation.document_id == DOC
    assert citation.filename == "sample-01-cbc-metabolic.pdf"
    assert citation.page == 1
    assert citation.quote_verified
    # the verified quote is expanded to its full line for context
    assert citation.snippet == "Hemoglobin 11.2 L g/dL 12.0-16.0"


def test_quote_check_tolerates_ocr_spacing_and_case(mock_openai):
    response = _answer(
        mock_openai,
        {
            "found": True,
            "answer": "11.2 g/dL",
            "citations": [{"source": 1, "quote": "hemoglobin   11.2  L"}],
        },
    )
    assert response.citations[0].quote_verified


def test_unverifiable_quote_keeps_source_but_uses_best_matching_line(mock_openai):
    response = _answer(
        mock_openai,
        {
            "found": True,
            "answer": "Hemoglobin was 11.2 g/dL.",
            "citations": [{"source": 1, "quote": "Hgb eleven point two"}],
        },
    )
    [citation] = response.citations
    assert not citation.quote_verified
    assert citation.snippet == "Hemoglobin 11.2 L g/dL 12.0-16.0"


def test_hallucinated_source_dropped_and_unsupported_answer_withheld(mock_openai):
    response = _answer(
        mock_openai,
        {"found": True, "answer": "It was 9.9.", "citations": [{"source": 7, "quote": "9.9"}]},
    )
    assert not response.found
    assert response.answer == NOT_FOUND_ANSWER
    assert response.citations == []


def test_model_reports_not_found(mock_openai):
    response = _answer(mock_openai, {"found": False, "answer": "", "citations": []})
    assert not response.found
    assert response.answer == NOT_FOUND_ANSWER


def test_duplicate_citations_are_collapsed(mock_openai):
    quote = {"source": 1, "quote": "Hemoglobin 11.2 L g/dL"}
    response = _answer(
        mock_openai, {"found": True, "answer": "11.2 g/dL", "citations": [quote, quote]}
    )
    assert len(response.citations) == 1


def test_no_retrieved_chunks_skips_the_llm(mock_openai):
    response = answer_question(mock_openai, model="m", question=QUESTION, chunks=[])
    assert not response.found
    mock_openai.chat.completions.create.assert_not_called()


def test_prompt_numbers_sources_and_omits_filenames():
    prompt = build_user_prompt(QUESTION, CHUNKS)
    assert '<source id="1" page="1">' in prompt
    assert '<source id="2" page="3">' in prompt
    assert "sample-01-cbc-metabolic.pdf" not in prompt  # filenames can contain PHI
    assert prompt.endswith(f"Question: {QUESTION}")
