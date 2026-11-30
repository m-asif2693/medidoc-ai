"""End-to-end API test against a real PostgreSQL + pgvector database.

OCR and the LLM are replaced by deterministic fakes, so this exercises everything
we own: HTTP layer, ingestion pipeline, SQL (HNSW + full-text + RRF), FHIR export,
and the init.sql schema/trigger. Run with:

    TEST_DATABASE_URL=postgresql://medidoc:<pw>@localhost:5433/medidoc pytest -m integration
"""

from __future__ import annotations

import json
import os
import re
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import repository
from app.config import Settings
from app.embeddings import OpenAIEmbedder
from app.main import create_app
from app.ocr import OcrPage
from app.services import Services, check_embedding_dimensions, create_pool
from tests.helpers import WordTokenizer, chat_completion

pytestmark = pytest.mark.integration

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if not DATABASE_URL:
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

INIT_SQL = (Path(__file__).resolve().parents[3] / "db" / "init.sql").read_text(encoding="utf-8")

# Two synthetic pages: hemoglobin is on page 2, so the citation must say page 2.
PAGES = [
    "SYNTHETIC - NOT REAL PATIENT DATA\nLakeside Reference Laboratory\n"
    "Patient: Jordan Sample  MRN: SYN-100234\nCollected: 2025-09-15",
    "COMPLETE BLOOD COUNT\nTest Result Flag Units Reference\n"
    "Hemoglobin 11.2 L g/dL 12.0-16.0\nPlatelets 245 x10^3/uL 150-400",
]
OTHER_PAGES = ["SYNTHETIC LIPID PANEL\nTriglycerides 210 H mg/dL <150"]
EXTRACTION = {
    "report_date": "2025-09-15",
    "tests": [
        {
            "test_name": "Hemoglobin",
            "value": 11.2,
            "unit": "g/dL",
            "reference_range": "12.0-16.0",
            "flag": "L",
        },
        {
            "test_name": "Platelets",
            "value": 245,
            "unit": "x10^3/uL",
            "reference_range": "150-400",
            "flag": "normal",
        },
    ],
}
_STOP = {"what", "was", "the", "value", "were", "which", "with"}


def hash_embedding(text: str, dims: int) -> list[float]:
    """Deterministic bag-of-words vector: texts sharing words have high cosine similarity."""
    vec = np.zeros(dims, dtype=np.float32)
    vec[0] = 0.05  # never all-zero (cosine distance would be undefined)
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vec[zlib.crc32(word.encode()) % dims] += 1.0
    return (vec / np.linalg.norm(vec)).tolist()


class FakeOcr:
    name = "fake-ocr"

    def __init__(self) -> None:
        self.pages_by_marker = {b"doc-a": PAGES, b"doc-b": OTHER_PAGES}

    def extract_pages(self, data: bytes, media_type: str) -> list[OcrPage]:
        pages = next(p for marker, p in self.pages_by_marker.items() if marker in data)
        return [OcrPage(page=i, text=text) for i, text in enumerate(pages, start=1)]


class FakeOpenAI:
    """Implements just the two SDK calls the service makes, recording every input
    so tests can assert that no identifiers ever reach the LLM provider."""

    def __init__(self) -> None:
        self.embeddings = SimpleNamespace(create=self._embed)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))
        self.calls: list[Any] = []

    def _embed(self, *, model: str, input: list[str], dimensions: int) -> Any:
        self.calls.append(input)
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=hash_embedding(text, dimensions))
                for i, text in enumerate(input)
            ]
        )

    def _chat(self, *, model: str, messages: list[dict], response_format: dict, **_: Any) -> Any:
        self.calls.append(messages)
        if response_format["json_schema"]["name"] == "lab_report":
            return chat_completion(json.dumps(EXTRACTION))
        # grounded answer: cite the first source line containing a question keyword
        prompt = messages[-1]["content"]
        question = prompt.rsplit("Question:", 1)[1].lower()
        keywords = {w for w in re.findall(r"[a-z0-9]+", question) if len(w) > 3} - _STOP
        for source_id, body in re.findall(
            r'<source id="(\d+)"[^>]*>\n(.*?)\n</source>', prompt, re.S
        ):
            for line in body.splitlines():
                if keywords & set(re.findall(r"[a-z0-9]+", line.lower())):
                    payload = {
                        "found": True,
                        "answer": line,
                        "citations": [{"source": int(source_id), "quote": line}],
                    }
                    return chat_completion(json.dumps(payload))
        return chat_completion(json.dumps({"found": False, "answer": "", "citations": []}))


@pytest.fixture(scope="module")
def client() -> Any:
    # Apply the real schema (idempotent) on a plain connection: the pool's configure
    # hook needs the `vector` type to exist already.
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(INIT_SQL)
        conn.execute("TRUNCATE documents CASCADE")

    settings = Settings(
        database_url=DATABASE_URL,
        llm_provider="openai",
        openai_api_key="sk-test-not-used",
        pseudonym_secret="integration-test-secret-123",
        _env_file=None,
    )
    pool = create_pool(DATABASE_URL, max_size=2)
    check_embedding_dimensions(pool, settings.embedding_dimensions)  # schema is vector(384)
    fake = FakeOpenAI()
    services = Services(
        settings=settings,
        pool=pool,
        llm=fake,
        embedder=OpenAIEmbedder(fake, model="fake", dimensions=settings.embedding_dimensions),
        ocr=FakeOcr(),
        tokenizer=WordTokenizer(),
    )
    with TestClient(create_app(lambda: services)) as test_client:
        yield test_client


def _upload(client: TestClient, marker: bytes, name: str) -> Any:
    return _upload_with(client, marker, name, {})


def _upload_with(client: TestClient, marker: bytes, name: str, headers: dict[str, str]) -> Any:
    return client.post(
        "/documents",
        headers=headers,
        files={"file": (name, b"%PDF-1.4 synthetic " + marker, "application/pdf")},
    )


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "database": "ok"}


def test_full_document_lifecycle(client):
    # upload -> OCR -> chunks -> embeddings -> extraction -> one transaction
    response = _upload(client, b"doc-a", "synthetic-a.pdf")
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc["page_count"] == 2
    assert doc["chunk_count"] == 2  # one per page; chunks never span pages
    assert doc["extraction_status"] == "succeeded"
    assert doc["duplicate"] is False
    tests = doc["extracted"]["tests"]
    assert [t["loinc_code"] for t in tests] == ["718-7", "777-3"]
    assert doc["extracted"]["patient_ref"].startswith("pt_")
    assert "SYN-100234" not in json.dumps(doc)  # MRN never leaves as structured data

    # identical bytes -> idempotent
    again = _upload(client, b"doc-a", "renamed.pdf")
    assert again.status_code == 200
    assert again.json()["duplicate"] is True and again.json()["id"] == doc["id"]

    listing = client.get("/documents").json()
    assert [d["id"] for d in listing].count(doc["id"]) == 1

    fhir = client.get(f"/documents/{doc['id']}/fhir")
    assert fhir.status_code == 200
    assert fhir.headers["content-type"].startswith("application/fhir+json")
    first = fhir.json()["entry"][0]["resource"]
    assert first["code"]["coding"][0]["code"] == "718-7"
    assert first["valueQuantity"]["value"] == 11.2

    chat = client.post(
        "/chat", json={"question": "What was the hemoglobin value?", "document_ids": [doc["id"]]}
    ).json()
    assert chat["found"] is True
    [citation] = chat["citations"]
    assert citation["page"] == 2
    assert citation["filename"] == "synthetic-a.pdf"
    assert "11.2" in citation["snippet"]
    assert citation["quote_verified"] is True
    assert chat["context"] is None  # only returned on request

    debug = client.post(
        "/chat",
        json={
            "question": "What was the hemoglobin value?",
            "document_ids": [doc["id"]],
            "include_context": True,
        },
    ).json()
    assert [c["rank"] for c in debug["context"]] == list(range(1, len(debug["context"]) + 1))
    assert debug["context"][0]["page"] == 2  # hybrid retrieval ranks the hemoglobin page first

    assert client.delete(f"/documents/{doc['id']}").status_code == 204
    assert client.get(f"/documents/{doc['id']}").status_code == 404


def test_document_filter_and_keyword_retrieval(client):
    a = _upload(client, b"doc-a", "synthetic-a.pdf").json()
    b = _upload(client, b"doc-b", "synthetic-b.pdf").json()

    question = "What were the triglycerides?"
    scoped = client.post("/chat", json={"question": question, "document_ids": [a["id"]]}).json()
    assert scoped["found"] is False  # triglycerides only exist in document b

    unscoped = client.post("/chat", json={"question": question}).json()
    assert unscoped["found"] is True
    assert unscoped["citations"][0]["document_id"] == b["id"]


def test_unknown_document_and_bad_input(client):
    assert client.get("/documents/00000000-0000-4000-8000-000000000000").status_code == 404
    assert client.get("/documents/not-a-uuid").status_code == 422
    bad = client.post("/documents", files={"file": ("x.exe", b"MZ\x90\x00", "image/png")})
    assert bad.status_code == 415  # magic bytes win over the claimed content type
    assert client.post("/chat", json={"question": "   "}).status_code == 422


def test_llm_never_sees_identifiers_and_every_access_is_audited(client):
    headers = {
        "X-User-Id": "u-clinician-7",
        "X-User-Role": "clinician",
        "X-Forwarded-For": "203.0.113.7, 10.0.0.2",
    }
    upload = _upload_with(client, b"doc-a", "synthetic-a.pdf", headers)
    assert upload.status_code in (200, 201)  # may already exist from an earlier test
    doc_id = upload.json()["id"]
    assert client.get(f"/documents/{doc_id}", headers=headers).status_code == 200
    assert client.get(f"/documents/{doc_id}/fhir", headers=headers).status_code == 200
    chat = client.post(
        "/chat",
        headers=headers,
        json={
            "question": "What was the hemoglobin for MRN SYN-100234?",
            "document_ids": [doc_id],
            "include_context": True,
        },
    ).json()

    # 1. PHI minimisation: across every embedding/chat call made in this module, the
    #    LLM provider received placeholders, never the identifiers.
    sent = json.dumps(client.app.state.services.llm.calls)
    for secret in ("Jordan Sample", "SYN-100234"):
        assert secret not in sent
    assert "[NAME]" in sent
    assert "[MRN]" in sent
    # chunks served back as context/snippets are the redacted ones
    assert any("[NAME]" in c["content"] for c in chat["context"])

    # 2. Audit trail: who, what, which resource, from where, outcome.
    pool = client.app.state.services.pool
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT action, resource, status_code, role, host(ip) FROM audit_logs "
            "WHERE user_id = 'u-clinician-7' ORDER BY id"
        ).fetchall()
    assert [r[0] for r in rows] == ["document.upload", "document.view", "fhir.export", "chat.query"]
    assert rows[0][1] == rows[1][1] == rows[2][1] == f"document:{doc_id}"
    assert rows[3][1] == f"documents:{doc_id}"  # question text is never stored
    assert [r[2] for r in rows][1:] == [200, 200, 200]
    assert {r[3] for r in rows} == {"clinician"}
    assert {r[4] for r in rows} == {"203.0.113.7"}  # first X-Forwarded-For hop


def test_failed_audit_write_withholds_the_response(client, monkeypatch):
    def audit_store_down(*_: Any, **__: Any) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(repository, "insert_audit_log", audit_store_down)
    response = client.get("/documents")
    assert response.status_code == 500
    assert "could not be audited" in response.json()["detail"]
    assert client.get("/health").status_code == 200  # non-PHI endpoints are unaffected


class _NonClosingServices(Services):
    def close(self) -> None:
        pass


def test_internal_token_is_enforced_when_configured(client):
    services = client.app.state.services
    settings = services.settings.model_copy(
        update={"internal_api_token": SecretStr("gateway-shared-secret-0123456789abcdef")}
    )
    # Share the module's pool, but don't let this app's shutdown close it.
    locked = _NonClosingServices(**{**vars(services), "settings": settings})
    with TestClient(create_app(lambda: locked)) as gated:
        assert gated.get("/health").status_code == 200  # health checks stay open
        assert gated.get("/documents").status_code == 401
        # raw non-ASCII header bytes (as a hostile client could send) -> 401, not 500
        bad = gated.get("/documents", headers={"X-Internal-Token": "wrong\xe9".encode("latin-1")})
        assert bad.status_code == 401
        ok = gated.get(
            "/documents", headers={"X-Internal-Token": "gateway-shared-secret-0123456789abcdef"}
        )
        assert ok.status_code == 200
        # Swagger shows an "Authorize" button for the scheme
        schemes = gated.get("/openapi.json").json()["components"]["securitySchemes"]
        assert schemes["APIKeyHeader"]["name"] == "X-Internal-Token"


def test_embedding_dimension_mismatch_fails_fast(client):
    pool = client.app.state.services.pool
    with pytest.raises(RuntimeError, match=r"vector\(384\).*EMBEDDING_DIMENSIONS=1536"):
        check_embedding_dimensions(pool, 1536)


def test_audit_log_is_append_only(client):
    pool = client.app.state.services.pool
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO audit_logs (user_id, role, action, resource, ip, status_code) "
            "VALUES ('u1', 'clinician', 'document.view', 'document:x', '127.0.0.1', 200)"
        )
    for statement in (
        "UPDATE audit_logs SET role = 'admin'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
    ):
        with pool.connection() as conn:
            with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
                conn.execute(statement)
            conn.rollback()
