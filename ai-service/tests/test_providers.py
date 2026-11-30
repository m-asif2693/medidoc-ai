"""Provider configuration (Groq / OpenAI / Azure), Groq's schema rejections, embedders."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import openai
import pytest
from pydantic import ValidationError

from app.chat import answer_question
from app.config import Settings
from app.embeddings import OpenAIEmbedder
from app.extraction import extract_lab_report
from app.llm import build_openai_client, schema_rejection
from app.repository import RetrievedChunk
from tests.helpers import chat_completion, embeddings_response

BASE = {
    "database_url": "postgresql://x@localhost/db",
    "pseudonym_secret": "unit-test-secret-0123456789",
    "_env_file": None,
}


def _settings(**overrides) -> Settings:
    return Settings(**{**BASE, **overrides})


# --- configuration ------------------------------------------------------------------


def test_groq_is_the_default_and_needs_its_key():
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        _settings()
    s = _settings(groq_api_key="gsk_test")
    assert s.llm_provider == "groq"
    assert s.chat_model == "openai/gpt-oss-120b"
    assert s.embedding_provider == "local"
    assert s.resolved_embedding_model == "Xenova/bge-small-en-v1.5"
    assert s.embedding_dimensions == 384


@pytest.mark.parametrize(
    ("overrides", "missing"),
    [
        ({"llm_provider": "openai"}, "OPENAI_API_KEY"),
        ({"llm_provider": "azure"}, "OPENAI_API_KEY"),
        ({"groq_api_key": "gsk_test", "embedding_provider": "openai"}, "OPENAI_API_KEY"),
    ],
)
def test_missing_provider_keys_fail_fast(overrides, missing):
    with pytest.raises(ValidationError, match=missing):
        _settings(**overrides)


def test_blank_env_values_count_as_unset():
    # docker compose passes ${OPENAI_API_KEY:-} through as ""
    s = _settings(groq_api_key="gsk_test", openai_api_key="", embedding_model="")
    assert s.openai_api_key is None
    assert s.resolved_embedding_model == "Xenova/bge-small-en-v1.5"
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        _settings(groq_api_key="  ")


def test_openai_embeddings_default_model():
    s = _settings(llm_provider="openai", openai_api_key="sk-x", embedding_provider="openai")
    assert s.resolved_embedding_model == "text-embedding-3-small"


def test_groq_client_points_at_groq():
    client = build_openai_client(_settings(groq_api_key="gsk_test"))
    assert str(client.base_url).startswith("https://api.groq.com/openai/v1")
    assert client.api_key == "gsk_test"


def test_openai_client_uses_default_base_url():
    client = build_openai_client(_settings(llm_provider="openai", openai_api_key="sk-x"))
    assert "api.openai.com" in str(client.base_url)


# --- Groq schema rejections ----------------------------------------------------------


def _bad_request(body: dict) -> openai.BadRequestError:
    response = SimpleNamespace(status_code=400, headers={}, request=SimpleNamespace())
    return openai.BadRequestError("bad request", response=response, body=body)  # type: ignore[arg-type]


REJECTION = {
    "message": "Generated JSON does not match the expected schema.",
    "type": "invalid_request_error",
    "code": "json_validate_failed",
    "failed_generation": '{"report_date": "2025-10-03", "tests": [{"test_name": "TSH"}]}',
}


def test_schema_rejection_detection():
    reason, failed = schema_rejection(_bad_request(REJECTION))
    assert "does not match" in reason
    assert failed.startswith('{"report_date"')
    assert schema_rejection(_bad_request({"error": REJECTION})) is not None  # nested shape
    assert schema_rejection(_bad_request({"code": "context_length_exceeded"})) is None
    assert schema_rejection(RuntimeError("boom")) is None


VALID = {
    "report_date": "2025-10-03",
    "tests": [
        {"test_name": "TSH", "value": 2.15, "unit": "mIU/L", "reference_range": "0.45-4.50",
         "flag": "normal"},
    ],
}  # fmt: skip


def test_extraction_retries_after_provider_schema_rejection(mock_openai):
    mock_openai.chat.completions.create.side_effect = [
        _bad_request(REJECTION),
        chat_completion(json.dumps(VALID)),
    ]
    report = extract_lab_report(mock_openai, model="openai/gpt-oss-120b", document_text="TSH 2.15")
    assert report.tests[0].value == 2.15
    retry_messages = mock_openai.chat.completions.create.call_args_list[1].kwargs["messages"]
    assert retry_messages[-2] == {"role": "assistant", "content": REJECTION["failed_generation"]}
    assert "did not match the required JSON schema" in retry_messages[-1]["content"]


def test_extraction_gives_up_after_repeated_rejections(mock_openai):
    from app.extraction import ExtractionError

    mock_openai.chat.completions.create.side_effect = [_bad_request(REJECTION)] * 2
    with pytest.raises(ExtractionError, match="schema rejected by provider"):
        extract_lab_report(mock_openai, model="m", document_text="x")


def test_other_bad_requests_are_not_swallowed(mock_openai):
    mock_openai.chat.completions.create.side_effect = _bad_request({"code": "model_not_found"})
    with pytest.raises(openai.BadRequestError):
        extract_lab_report(mock_openai, model="m", document_text="x")


def test_chat_retries_once_after_schema_rejection(mock_openai):
    chunk = RetrievedChunk(
        chunk_id=1,
        document_id=__import__("uuid").uuid4(),
        filename="a.pdf",
        page=2,
        chunk_index=0,
        content="TSH 2.15 mIU/L 0.45-4.50",
    )
    answer = {
        "found": True,
        "answer": "TSH was 2.15 mIU/L.",
        "citations": [{"source": 1, "quote": "TSH 2.15 mIU/L"}],
    }
    mock_openai.chat.completions.create.side_effect = [
        _bad_request(REJECTION),
        chat_completion(json.dumps(answer)),
    ]
    response = answer_question(mock_openai, model="m", question="TSH?", chunks=[chunk])
    assert response.found and response.citations[0].page == 2


# --- embedders --------------------------------------------------------------------------


def test_openai_embedder(mock_openai):
    mock_openai.embeddings.create.return_value = embeddings_response([[0.1, 0.2, 0.3]])
    embedder = OpenAIEmbedder(mock_openai, model="text-embedding-3-small", dimensions=3)
    assert embedder.embed_query("hemoglobin?") == [0.1, 0.2, 0.3]
    kwargs = mock_openai.embeddings.create.call_args.kwargs
    assert kwargs["dimensions"] == 3 and kwargs["input"] == ["hemoglobin?"]


def test_local_embedder_real_model():
    """Runs the real bge-small ONNX model when it is available locally (it is baked
    into the Docker image); skipped elsewhere, e.g. offline CI without the model."""
    pytest.importorskip("onnxruntime")
    pytest.importorskip("tokenizers")
    from app.embeddings import LocalEmbedder

    try:
        embedder = LocalEmbedder(
            "Xenova/bge-small-en-v1.5", onnx_file="onnx/model_quantized.onnx", dimensions=384
        )
    except Exception as exc:  # model not downloadable here
        pytest.skip(f"bge-small model unavailable: {exc}")

    rows = ["Hemoglobin 11.2 L g/dL 12.0-16.0", "Sodium 138 mmol/L 136-145",
            "Recommend repeat basic metabolic panel in 1 week."]  # fmt: skip
    docs = np.array(embedder.embed_documents(rows))
    query = np.array(embedder.embed_query("What was the hemoglobin value?"))
    assert docs.shape == (3, 384)
    assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-3)  # unit vectors
    sims = docs @ query
    assert int(np.argmax(sims)) == 0, sims  # the hemoglobin row is the nearest
