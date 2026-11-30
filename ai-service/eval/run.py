"""Run the golden-set evaluation against a running AI service.

    cd ai-service
    python -m eval.run                          # judge: same provider as the service
    python -m eval.run --judge-model <model>    # pick another judge model
    python -m eval.run --no-judge               # retrieval + citation metrics only (no key)
    python -m eval.run --scope all              # search across all documents (harder)
    python -m eval.run --fail-under 0.8         # non-zero exit below 80% correctness (CI)

Uploads the sample PDFs (idempotent: the service dedupes by sha256), asks every golden
question via POST /chat with include_context=true, scores the answers, prints summary
and per-question tables, and writes a JSON report to eval/results/.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import openai
from dotenv import load_dotenv

from .judge import LlmJudge
from .metrics import GoldenItem, ItemResult, first_hit_rank, summarize

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parents[1]


def load_golden(path: Path) -> list[GoldenItem]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [GoldenItem(**item) for item in data["items"]]


def ingest_documents(
    http: httpx.Client, filenames: Iterable[str], samples_dir: Path, *, log: Any = print
) -> dict[str, str]:
    """Upload each sample PDF; returns filename -> document_id."""
    ids: dict[str, str] = {}
    for name in sorted(set(filenames)):
        with (samples_dir / name).open("rb") as fh:
            response = http.post("/documents", files={"file": (name, fh, "application/pdf")})
        response.raise_for_status()
        doc = response.json()
        ids[name] = doc["id"]
        state = "already ingested" if doc.get("duplicate") else "ingested"
        log(
            f"  {name}: {state} ({doc['page_count']} pages, {doc['test_count']} lab results, "
            f"extraction {doc['extraction_status']})"
        )
    return ids


def evaluate_item(
    http: httpx.Client,
    item: GoldenItem,
    doc_ids: dict[str, str],
    judge: LlmJudge | None,
    *,
    scope: str,
) -> ItemResult:
    doc_id = doc_ids[item.document]
    result = ItemResult(
        id=item.id,
        question=item.question,
        answerable=item.answerable,
        expected_answer=item.expected_answer,
        expected=(doc_id, item.expected_page) if item.answerable else None,
    )
    payload: dict[str, Any] = {"question": item.question, "include_context": True}
    if scope == "document":
        payload["document_ids"] = [doc_id]

    started = time.perf_counter()
    try:
        response = http.post("/chat", json=payload)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        result.error = f"{type(exc).__name__}: {exc}"
        return result
    result.latency_ms = round((time.perf_counter() - started) * 1000)

    body = response.json()
    context = body.get("context") or []
    result.answer, result.found = body["answer"], body["found"]
    result.cited = [(c["document_id"], c["page"]) for c in body["citations"]]
    result.retrieved = [(c["document_id"], c["page"]) for c in context]

    if not item.answerable:
        # Deterministic check, no judge needed: declining is the correct behaviour.
        result.correct = not result.found
        result.correctness_reason = (
            "correctly declined" if result.correct else "answered an unanswerable question"
        )
        return result
    if judge is None:
        return result
    if not result.found:
        result.correct = False
        result.correctness_reason = "system declined to answer"
        return result

    assert item.expected_answer is not None
    try:
        verdict = judge.correctness(item.question, item.expected_answer, result.answer)
        result.correct, result.correctness_reason = verdict.correct, verdict.reasoning
        faith = judge.faithfulness(result.answer, [c["content"] for c in context])
        result.faithfulness = round(faith.score, 4)
        result.unsupported_claims = [c.claim for c in faith.claims if not c.supported]
    except openai.OpenAIError as exc:  # keep the run going; item stays unjudged
        result.correctness_reason = f"judge error: {type(exc).__name__}"
    return result


def run_eval(
    http: httpx.Client,
    golden: Sequence[GoldenItem],
    judge: LlmJudge | None,
    *,
    samples_dir: Path,
    scope: str,
    log: Any = print,
) -> list[ItemResult]:
    log("Ingesting sample documents:")
    doc_ids = ingest_documents(http, [g.document for g in golden], samples_dir, log=log)
    log("Asking questions:")
    results = []
    for n, item in enumerate(golden, start=1):
        result = evaluate_item(http, item, doc_ids, judge, scope=scope)
        results.append(result)
        status = "ERROR" if result.error else ("found" if result.found else "not found")
        log(f"  [{n:>2}/{len(golden)}] {item.id}: {status}")
    return results


# --- reporting ---------------------------------------------------------------


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    cells = [[str(c) for c in row] for row in [headers, *rows]]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    rule = "+" + "+".join("-" * (w + 2) for w in widths) + "+"

    def line(row: list[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) + " |"

    return "\n".join([rule, line(cells[0]), rule, *(line(r) for r in cells[1:]), rule])


def _fmt(value: Any, kind: str) -> str:
    if value is None:
        return "n/a"
    if kind == "pct":
        return f"{value:.1%}"
    if kind == "ms":
        return f"{value} ms"
    return f"{value:.3f}"


def summary_table(summary: dict[str, Any], k: int) -> str:
    rows = [
        ("Retrieval hit@1", "retrieval_hit@1", "pct"),
        ("Retrieval hit@3", "retrieval_hit@3", "pct"),
        (f"Retrieval hit@{k}", f"retrieval_hit@{k}", "pct"),
        ("Retrieval MRR", "retrieval_mrr", "num"),
        ("Citation page hit rate", "citation_page_hit_rate", "pct"),
        ("Answer correctness (judge + abstention)", "answer_correctness", "pct"),
        ("Faithfulness (judge, supported claims)", "faithfulness", "pct"),
        ("Abstention accuracy (unanswerable)", "abstention_accuracy", "pct"),
        ("Latency mean", "latency_ms_mean", "ms"),
        ("Latency p95", "latency_ms_p95", "ms"),
    ]
    return _table(
        ["Metric", "Value"], [(label, _fmt(summary[key], kind)) for label, key, kind in rows]
    )


def items_table(results: Sequence[ItemResult]) -> str:
    def yn(value: bool | None) -> str:
        return "-" if value is None else ("yes" if value else "NO")

    rows = []
    for r in results:
        if r.error:
            rows.append((r.id, "ERROR", "", "", "", "", ""))
            continue
        rank = first_hit_rank(r.retrieved, r.expected)
        pages = sorted({page for _, page in r.cited})
        rows.append(
            (
                r.id,
                "-" if not r.answerable else (rank or "miss"),
                ",".join(map(str, pages)) or "-",
                yn(r.found),
                yn(r.correct),
                "-" if r.faithfulness is None else f"{r.faithfulness:.0%}",
                r.latency_ms,
            )
        )
    headers = ["question", "hit rank", "cited pages", "found", "correct", "faithful", "ms"]
    return _table(headers, rows)


def save_report(path: Path, results: Sequence[ItemResult], summary: dict, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "config": config,
        "summary": summary,
        "items": [asdict(r) for r in results],
    }
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")


# --- CLI ---------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--base-url", default=os.environ.get("AI_SERVICE_URL", "http://localhost:8000")
    )
    parser.add_argument("--golden", type=Path, default=EVAL_DIR / "golden_set.json")
    parser.add_argument("--samples-dir", type=Path, default=REPO_ROOT / "sample-data")
    parser.add_argument(
        "--scope",
        choices=["document", "all"],
        default="document",
        help="document: restrict each question to its document (default)",
    )
    parser.add_argument("--k", type=int, default=6, help="chunks given to the model (context size)")
    parser.add_argument(
        "--judge-model",
        default=os.environ.get("JUDGE_MODEL"),
        help="default: openai/gpt-oss-120b on Groq, gpt-4o-mini on OpenAI",
    )
    parser.add_argument("--no-judge", action="store_true", help="skip LLM-as-judge metrics")
    parser.add_argument("--timeout", type=float, default=300.0, help="HTTP timeout (seconds)")
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        help="exit 1 if answer correctness is below this (0-1)",
    )
    parser.add_argument("--out", type=Path, default=None, help="JSON report path")
    return parser.parse_args(argv)


def judge_client() -> tuple[openai.OpenAI, str] | str:
    """The judge uses the same provider as the service (LLM_PROVIDER, default groq).

    Returns (client, default judge model), or an error message if the key is missing.
    """
    provider = os.environ.get("LLM_PROVIDER", "groq").strip().lower()
    if provider == "groq":
        key = os.environ.get("GROQ_API_KEY")
        if not key:
            return "GROQ_API_KEY is not set (needed by the judge). Set it or use --no-judge."
        base_url = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
        return openai.OpenAI(api_key=key, base_url=base_url, max_retries=5), "openai/gpt-oss-120b"
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        return "OPENAI_API_KEY is not set (needed by the judge). Set it or use --no-judge."
    return openai.OpenAI(api_key=key, max_retries=5), "gpt-4o-mini"


def main(argv: Sequence[str] | None = None) -> int:
    # Before parsing: JUDGE_MODEL / keys may come from .env (real env vars win).
    load_dotenv(REPO_ROOT / ".env")
    args = _parse_args(argv)

    judge: LlmJudge | None = None
    if not args.no_judge:
        built = judge_client()
        if isinstance(built, str):
            print(built, file=sys.stderr)
            return 2
        client, default_model = built
        judge = LlmJudge(client, args.judge_model or default_model)

    golden = load_golden(args.golden)
    print(
        f"MediDoc eval: {len(golden)} questions -> {args.base_url} "
        f"(scope={args.scope}, judge={judge.model if judge else 'off'})"
    )
    # The AI service requires the gateway's internal token when one is configured.
    headers = {}
    if token := os.environ.get("INTERNAL_API_TOKEN"):
        headers["X-Internal-Token"] = token
    with httpx.Client(base_url=args.base_url, timeout=args.timeout, headers=headers) as http:
        try:
            http.get("/health").raise_for_status()
        except httpx.HTTPError as exc:
            print(f"AI service not reachable at {args.base_url}: {exc}", file=sys.stderr)
            return 2
        results = run_eval(http, golden, judge, samples_dir=args.samples_dir, scope=args.scope)

    summary = summarize(results, k=args.k)
    print()
    print(summary_table(summary, args.k))
    print()
    print(items_table(results))

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or EVAL_DIR / "results" / f"eval-{stamp}.json"
    config = {
        "base_url": args.base_url,
        "scope": args.scope,
        "k": args.k,
        "judge_model": judge.model if judge else None,
        "golden_set": str(args.golden.name),
    }
    save_report(out, results, summary, config)
    print(f"\nReport written to {out}")

    correctness = summary["answer_correctness"]
    if args.fail_under is not None and correctness is not None and correctness < args.fail_under:
        print(
            f"FAIL: answer correctness {correctness:.1%} < {args.fail_under:.1%}", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
