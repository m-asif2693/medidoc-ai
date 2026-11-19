"""Test doubles shared across the suite."""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any


class WordTokenizer:
    """Deterministic, offline tokenizer: one token per whitespace-separated word.

    Makes chunking arithmetic in tests obvious (a 5-word line costs 5 tokens).
    """

    def __init__(self) -> None:
        self._ids: dict[str, int] = {}
        self._words: list[str] = []

    def encode(self, text: str) -> list[int]:
        out = []
        for word in text.split():
            if word not in self._ids:
                self._ids[word] = len(self._words)
                self._words.append(word)
            out.append(self._ids[word])
        return out

    def decode(self, tokens: Sequence[int]) -> str:
        return " ".join(self._words[t] for t in tokens)


def chat_completion(
    content: str | None, *, refusal: str | None = None, finish_reason: str = "stop"
) -> Any:
    """Minimal object shaped like openai's ChatCompletion."""
    message = SimpleNamespace(content=content, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)])


def embeddings_response(vectors: Sequence[Sequence[float]]) -> Any:
    """Minimal object shaped like openai's CreateEmbeddingResponse."""
    return SimpleNamespace(
        data=[SimpleNamespace(index=i, embedding=list(v)) for i, v in enumerate(vectors)]
    )
