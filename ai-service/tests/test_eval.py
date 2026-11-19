"""Evaluation harness: metric math, the LLM judge (mocked OpenAI), and a full run
against an in-memory fake of the AI service (httpx.MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from eval.judge import ClaimCheck, CorrectnessVerdict, FaithfulnessVerdict, LlmJudge
from eval.metrics import GoldenItem, ItemResult, first_hit_rank, summarize
from eval.run import items_table, load_golden, run_eval, save_report, summary_table
from tests.helpers import chat_completion

# --- metrics -------------------------------------------------------------------


def test_first_hit_rank():
    retrieved = [("d1", 2), ("d1", 1), ("d2", 1)]
    assert first_hit_rank(retrieved, ("d1", 1)) == 2
    assert first_hit_rank(retrieved, ("d2", 1)) == 3
    assert first_hit_rank(retrieved, ("d1", 3)) is None
    assert first_hit_rank(retrieved, None) is None


def _result(**overrides) -> ItemResult:
    base = {
        "id": "q",
        "question": "?",
        "answerable": True,
        "expected_answer": "x",
        "expected": ("d1", 1),
        "found": True,
    }
    return ItemResult(**{**base, **overrides})


def test_summarize():
    results = [
        # rank 1, cited, correct, fully faithful
        _result(
            retrieved=[("d1", 1)], cited=[("d1", 1)], correct=True, faithfulness=1.0, latency_ms=100
        ),
        # rank 2, wrong page cited, incorrect, half the claims supported
        _result(
            retrieved=[("d1", 2), ("d1", 1)],
            cited=[("d1", 2)],
            correct=False,
            faithfulness=0.5,
            latency_ms=300,
        ),
        # retrieval miss, declined
        _result(retrieved=[("d1", 3)], found=False, correct=False, latency_ms=200),
        # unanswerable, correctly declined
        _result(
            answerable=False,
            expected_answer=None,
            expected=None,
            found=False,
            correct=True,
            latency_ms=50,
        ),
        # transport error: excluded from every metric
        _result(error="ConnectError"),
    ]
    s = summarize(results, k=6)
    assert (s["questions"], s["answerable"], s["unanswerable"], s["errors"]) == (5, 3, 1, 1)
    assert s["retrieval_hit@1"] == pytest.approx(1 / 3, abs=1e-4)
    assert s["retrieval_hit@6"] == pytest.approx(2 / 3, abs=1e-4)
    assert s["retrieval_mrr"] == pytest.approx((1 + 0.5 + 0) / 3, abs=1e-4)
    assert s["citation_page_hit_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert s["answer_correctness"] == pytest.approx(2 / 4)  # 2 of 4 judged items
    assert s["faithfulness"] == pytest.approx(0.75)
    assert s["abstention_accuracy"] == 1.0
    assert s["latency_ms_mean"] == round((100 + 300 + 200 + 50) / 4)
    assert s["latency_ms_p95"] == 300


def test_summarize_empty_metrics_are_none():
    s = summarize([], k=6)
    assert s["retrieval_hit@1"] is None
    assert s["answer_correctness"] is None
    assert s["latency_ms_p95"] is None


def test_golden_set_is_well_formed():
    golden = load_golden(__import__("eval.run").run.EVAL_DIR / "golden_set.json")
    assert len(golden) >= 15
    assert len({g.id for g in golden}) == len(golden)
    assert any(not g.answerable for g in golden)
    for g in golden:
        assert g.question.strip()
        assert (g.expected_page is None) == (not g.answerable)


# --- judge (mocked OpenAI) ---------------------------------------------------------


def test_judge_uses_strict_structured_output(mock_openai):
    mock_openai.chat.completions.create.return_value = chat_completion(
        json.dumps({"reasoning": "Same value and flag.", "correct": True})
    )
    verdict = LlmJudge(mock_openai, "gpt-4o").correctness("Q?", "11.2 g/dL L", "11.2 (low)")
    assert verdict.correct
    kwargs = mock_openai.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "gpt-4o"
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"]["json_schema"]["strict"] is True
    # rationale is generated before the verdict
    assert list(kwargs["response_format"]["json_schema"]["schema"]["properties"]) == [
        "reasoning",
        "correct",
    ]


def test_faithfulness_score():
    verdict = FaithfulnessVerdict(
        claims=[ClaimCheck(claim="a", supported=True), ClaimCheck(claim="b", supported=False)]
    )
    assert verdict.score == 0.5
    assert FaithfulnessVerdict(claims=[]).score == 1.0


# --- full run against a fake service -------------------------------------------------


class FakeJudge:
    model = "fake-judge"

    def correctness(self, question, reference, candidate):
        ok = reference.split()[0] in candidate  # same leading value
        return CorrectnessVerdict(reasoning="compared values", correct=ok)

    def faithfulness(self, answer, contexts):
        supported = any(answer.split()[0] in c for c in contexts)
        return FaithfulnessVerdict(claims=[ClaimCheck(claim=answer, supported=supported)])


def _chat_body(*, found, answer, cited_pages, context_pages):
    ctx = [
        {
            "rank": i,
            "document_id": "doc-a",
            "filename": "a.pdf",
            "page": p,
            "content": f"page {p}: Hemoglobin 11.2 L g/dL; Potassium 5.4 H mmol/L",
        }
        for i, p in enumerate(context_pages, start=1)
    ]
    cites = [
        {
            "document_id": "doc-a",
            "filename": "a.pdf",
            "page": p,
            "snippet": "s",
            "quote_verified": True,
        }
        for p in cited_pages
    ]
    return {"answer": answer, "found": found, "citations": cites, "context": ctx}


def test_run_eval_against_fake_service(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 synthetic")
    golden = [
        GoldenItem("hgb", "a.pdf", "What was the hemoglobin value?", "11.2 g/dL, low", 1),
        GoldenItem("k", "a.pdf", "What was the potassium?", "5.4 mmol/L, high", 2),
        GoldenItem("vitd", "a.pdf", "What was the vitamin D level?", None, None),
    ]
    seen_payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/documents":
            return httpx.Response(
                201,
                json={
                    "id": "doc-a",
                    "page_count": 2,
                    "test_count": 2,
                    "extraction_status": "succeeded",
                    "duplicate": False,
                },
            )
        payload = json.loads(request.content)
        seen_payloads.append(payload)
        question = payload["question"]
        if "hemoglobin" in question:
            body = _chat_body(
                found=True, answer="11.2 g/dL (L)", cited_pages=[1], context_pages=[1, 2]
            )
        elif "potassium" in question:  # answer right, but cites the wrong page
            body = _chat_body(
                found=True, answer="5.4 mmol/L, high", cited_pages=[1], context_pages=[1, 2]
            )
        else:
            body = _chat_body(found=False, answer="not found", cited_pages=[], context_pages=[1])
        return httpx.Response(200, json=body)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ai") as http:
        results = run_eval(
            http, golden, FakeJudge(), samples_dir=tmp_path, scope="document", log=lambda *_: None
        )

    assert all(p["document_ids"] == ["doc-a"] and p["include_context"] for p in seen_payloads)
    s = summarize(results, k=6)
    assert s["retrieval_hit@1"] == 0.5  # hemoglobin at rank 1, potassium page at rank 2
    assert s["retrieval_hit@3"] == 1.0
    assert s["retrieval_mrr"] == 0.75
    assert s["citation_page_hit_rate"] == 0.5
    assert s["answer_correctness"] == 1.0  # both judged correct + correct abstention
    assert s["abstention_accuracy"] == 1.0
    assert s["faithfulness"] == 1.0

    # reporting doesn't crash and the JSON report round-trips
    assert "Retrieval MRR" in summary_table(s, 6)
    assert "hgb" in items_table(results)
    out = tmp_path / "report.json"
    save_report(out, results, s, {"scope": "document"})
    assert json.loads(out.read_text())["summary"]["retrieval_mrr"] == 0.75
