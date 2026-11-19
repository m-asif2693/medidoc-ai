"""Token counting in the embedding model's own token space."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class Tokenizer(Protocol):
    def encode(self, text: str) -> list[int]: ...

    def decode(self, tokens: Sequence[int]) -> str: ...


class TiktokenTokenizer:
    """cl100k_base is the tokenizer of text-embedding-3-small, so "500 tokens"
    means 500 tokens to the model that embeds the chunk."""

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        import tiktoken  # imported lazily: first use downloads the BPE file (cached)

        self._enc = tiktoken.get_encoding(encoding_name)

    def encode(self, text: str) -> list[int]:
        # encode_ordinary: treat "<|endoftext|>" in a document as plain text instead
        # of raising -- uploaded content is untrusted.
        return self._enc.encode_ordinary(text)

    def decode(self, tokens: Sequence[int]) -> str:
        return self._enc.decode(list(tokens))
