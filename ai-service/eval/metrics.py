"""Evaluation metrics. Pure functions over per-question results, unit-tested.

Retrieval and generation are scored separately, so a low score points at the stage
that needs work:

* retrieval hit@k / MRR -- is the page holding the answer among the top-k chunks given
  to the model (rank after RRF fusion)? A miss here caps everything downstream.
* citation page hit -- did the answer cite that page?
* answer correctness -- LLM judge: does the answer state the reference's key facts?
  For unanswerable questions: did the system decline (found=false)?
* faithfulness -- LLM judge: share of the answer's claims supported by the context the
  model was given (hallucination check, independent of the reference answer).
* abstention accuracy -- on unanswerable questions, how often the system said
  "not found" instead of inventing an answer.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

PageRef = tuple[str, int]  # (document_id, page)


@dataclass
class GoldenItem:
    id: str
    document: str  # sample filename
    question: str
    expected_answer: str | None  # None -> unanswerable
    expected_page: int | None

    @property
    def answerable(self) -> bool:
        return self.expected_answer is not None


@dataclass
class ItemResult:
    id: str
    question: str
    answerable: bool
    expected_answer: str | None
    expected: PageRef | None  # (document_id, page) holding the answer
    answer: str = ""
    found: bool = False
    cited: list[PageRef] = field(default_factory=list)
    retrieved: list[PageRef] = field(default_factory=list)  # fused rank order
    latency_ms: int = 0
    correct: bool | None = None  # None = not judged
    correctness_reason: str | None = None
    faithfulness: float | None = None  # supported claims / all claims
    unsupported_claims: list[str] = field(default_factory=list)
    error: str | None = None


def first_hit_rank(retrieved: Sequence[PageRef], expected: PageRef | None) -> int | None:
    """1-based rank of the first retrieved chunk on the expected page, or None."""
    if expected is None:
        return None
    for rank, ref in enumerate(retrieved, start=1):
        if ref == expected:
            return rank
    return None


def _rate(values: Sequence[bool]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _avg(values: Sequence[float]) -> float | None:
    return round(mean(values), 4) if values else None


def _percentile(values: Sequence[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)  # nearest-rank method
    return ordered[index]


def summarize(results: Sequence[ItemResult], *, k: int) -> dict[str, Any]:
    ok = [r for r in results if r.error is None]
    answerable = [r for r in ok if r.answerable]
    unanswerable = [r for r in ok if not r.answerable]
    ranks = [first_hit_rank(r.retrieved, r.expected) for r in answerable]
    latencies = [r.latency_ms for r in ok]

    return {
        "questions": len(results),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "errors": len(results) - len(ok),
        "retrieval_hit@1": _rate([r is not None and r <= 1 for r in ranks]),
        "retrieval_hit@3": _rate([r is not None and r <= 3 for r in ranks]),
        f"retrieval_hit@{k}": _rate([r is not None and r <= k for r in ranks]),
        "retrieval_mrr": _avg([1 / r if r else 0.0 for r in ranks]),
        "citation_page_hit_rate": _rate([r.expected in r.cited for r in answerable]),
        "answer_correctness": _rate([r.correct for r in ok if r.correct is not None]),
        "faithfulness": _avg([r.faithfulness for r in answerable if r.faithfulness is not None]),
        "abstention_accuracy": _rate([not r.found for r in unanswerable]),
        "latency_ms_mean": round(mean(latencies)) if latencies else None,
        "latency_ms_p95": _percentile(latencies, 95),
    }
