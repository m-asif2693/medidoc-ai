"""LLM-as-judge for answer correctness and faithfulness (OpenAI Structured Outputs).

Limitations (also in the README): judges are themselves models. They can be lenient,
favour verbose answers, or miss subtle numeric errors, and results vary with the judge
model and prompt. Mitigations used here: temperature 0, binary verdicts instead of
1-10 scales, a written rationale *before* the verdict, claim-level checks for
faithfulness, and deterministic checks (page hits, abstention) wherever possible.
Judge scores should be spot-checked by a human, especially before trusting a change.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.llm import response_format, schema_rejection

M = TypeVar("M", bound=BaseModel)

CORRECTNESS_PROMPT = """\
You grade answers produced by a clinical document question-answering system.
Compare the CANDIDATE answer with the REFERENCE answer to the QUESTION.

The candidate is correct if it states the reference's key facts (numeric values, units,
high/low flags, named items) without contradicting any of them. Extra detail is fine
if it does not contradict the reference. Wording and formatting differences do not
matter. It is incorrect if a key fact is missing or wrong, or if it says the
information is not available. Write your reasoning first, then the verdict."""

FAITHFULNESS_PROMPT = """\
You check whether an answer is grounded in the provided context excerpts.
Split the ANSWER into atomic factual claims. For each claim decide whether the CONTEXT
directly supports it. Use no outside knowledge. Numbers and units must match the
context exactly. Restating the question or saying "the document shows" is not a claim."""


class CorrectnessVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Field order matters: the rationale is generated before the verdict.
    reasoning: str = Field(description="One or two sentences comparing the key facts.")
    correct: bool


class ClaimCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str
    supported: bool


class FaithfulnessVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[ClaimCheck]

    @property
    def score(self) -> float:
        if not self.claims:
            return 1.0
        return sum(c.supported for c in self.claims) / len(self.claims)


class LlmJudge:
    def __init__(self, client: Any, model: str) -> None:
        self._client = client
        self.model = model

    def correctness(self, question: str, reference: str, candidate: str) -> CorrectnessVerdict:
        content = f"QUESTION: {question}\n\nREFERENCE: {reference}\n\nCANDIDATE: {candidate}"
        return self._ask(CORRECTNESS_PROMPT, content, CorrectnessVerdict, "correctness")

    def faithfulness(self, answer: str, contexts: Sequence[str]) -> FaithfulnessVerdict:
        context = "\n\n".join(f"[{i}] {text}" for i, text in enumerate(contexts, start=1))
        content = f"CONTEXT:\n{context}\n\nANSWER: {answer}"
        return self._ask(FAITHFULNESS_PROMPT, content, FaithfulnessVerdict, "faithfulness")

    def _ask(self, system: str, user: str, model: type[M], name: str) -> M:
        request = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": response_format(model, name),
            "temperature": 0,
        }
        try:
            completion = self._client.chat.completions.create(**request)
        except Exception as exc:
            if schema_rejection(exc) is None:  # Groq's post-generation schema check
                raise
            completion = self._client.chat.completions.create(**request)
        return model.model_validate_json(completion.choices[0].message.content or "")
