"""Page-aware, line-preserving chunking.

Design:
* Chunks never cross a page boundary, so every chunk has exactly one page to cite.
* The packing unit is a *line*, not a raw token window. Lab reports are tables: a
  fixed token window can cut "Hemoglobin 11.2 L" away from "g/dL 12.0-16.0" and
  destroy the row's meaning. Whole lines are packed greedily up to `max_tokens`.
* Overlap is whole trailing lines totalling <= `overlap_tokens`, so context that
  straddles a chunk boundary (e.g. a table header) is still retrievable.
* Only a single line longer than `max_tokens` (rare: OCR of dense prose with no line
  breaks) falls back to a hard token split.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .tokenizer import Tokenizer


@dataclass(frozen=True)
class PageText:
    page: int  # 1-based
    text: str


@dataclass(frozen=True)
class TextChunk:
    page: int
    chunk_index: int  # position within the whole document, 0-based
    content: str
    token_count: int


@dataclass(frozen=True)
class _Unit:
    text: str
    tokens: int


def chunk_pages(
    pages: Iterable[PageText],
    tokenizer: Tokenizer,
    *,
    max_tokens: int = 500,
    overlap_tokens: int = 50,
) -> list[TextChunk]:
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if not 0 <= overlap_tokens < max_tokens:
        raise ValueError("overlap_tokens must be >= 0 and < max_tokens")

    chunks: list[TextChunk] = []
    for page in pages:
        units = _split_units(page.text, tokenizer, max_tokens)
        for content in _pack(units, max_tokens, overlap_tokens):
            chunks.append(
                TextChunk(
                    page=page.page,
                    chunk_index=len(chunks),
                    content=content,
                    token_count=len(tokenizer.encode(content)),
                )
            )
    return chunks


def _split_units(text: str, tokenizer: Tokenizer, max_tokens: int) -> list[_Unit]:
    units: list[_Unit] = []
    for raw_line in text.splitlines():
        # Collapse OCR spacing (column padding) -- irrelevant for embeddings and FTS.
        line = " ".join(raw_line.split())
        if not line:
            continue
        for piece in _hard_split(line, tokenizer, max_tokens):
            units.append(_Unit(piece, len(tokenizer.encode(piece))))
    return units


def _hard_split(text: str, tokenizer: Tokenizer, max_tokens: int) -> list[str]:
    tokens = tokenizer.encode(text)
    if len(tokens) <= max_tokens:
        return [text]
    pieces: list[str] = []
    for start in range(0, len(tokens), max_tokens):
        piece = tokenizer.decode(tokens[start : start + max_tokens]).strip()
        if not piece:
            continue
        if len(tokenizer.encode(piece)) <= max_tokens:
            pieces.append(piece)
        else:
            # BPE round-trips are not always length-preserving (e.g. a cut inside a
            # multi-byte character). Halve and recurse; strings shrink, so this ends.
            mid = len(piece) // 2
            pieces.extend(_hard_split(piece[:mid], tokenizer, max_tokens))
            pieces.extend(_hard_split(piece[mid:], tokenizer, max_tokens))
    return pieces


def _cost(units: Sequence[_Unit]) -> int:
    # Upper bound on the joined length: one extra token per "\n" separator.
    # (Joining can merge tokens across the newline but never adds more.)
    return sum(u.tokens for u in units) + max(len(units) - 1, 0)


def _pack(units: Sequence[_Unit], max_tokens: int, overlap_tokens: int) -> list[str]:
    chunks: list[str] = []
    current: list[_Unit] = []

    for unit in units:
        if current and _cost([*current, unit]) > max_tokens:
            chunks.append("\n".join(u.text for u in current))
            current = _overlap_tail(current, overlap_tokens)
            # Drop overlap lines from the front until the new line fits.
            while current and _cost([*current, unit]) > max_tokens:
                current.pop(0)
        current.append(unit)

    # The last unit appended is never emitted inside the loop, so the remainder
    # always contains new content.
    if current:
        chunks.append("\n".join(u.text for u in current))
    return chunks


def _overlap_tail(units: Sequence[_Unit], overlap_tokens: int) -> list[_Unit]:
    tail: list[_Unit] = []
    for unit in reversed(units):
        if _cost([unit, *tail]) > overlap_tokens:
            break
        tail.insert(0, unit)
    return tail
