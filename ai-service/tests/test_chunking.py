from __future__ import annotations

import itertools

import pytest

from app.chunking import PageText, chunk_pages


def _lines(n: int, *, words: int = 5, prefix: str = "l") -> str:
    """n lines of `words` unique words each, e.g. 'l3w0 l3w1 ...'."""
    return "\n".join(" ".join(f"{prefix}{i}w{j}" for j in range(words)) for i in range(n))


def test_short_page_is_one_chunk(word_tokenizer):
    chunks = chunk_pages(
        [PageText(1, "Hemoglobin 11.2 L g/dL 12.0-16.0")],
        word_tokenizer,
        max_tokens=50,
        overlap_tokens=5,
    )
    assert len(chunks) == 1
    assert (chunks[0].page, chunks[0].chunk_index) == (1, 0)
    assert chunks[0].content == "Hemoglobin 11.2 L g/dL 12.0-16.0"
    assert chunks[0].token_count == 5


def test_chunks_never_cross_page_boundaries(word_tokenizer):
    pages = [
        PageText(1, _lines(30, prefix="p1l")),
        PageText(2, _lines(30, prefix="p2l")),
        PageText(3, ""),
    ]
    chunks = chunk_pages(pages, word_tokenizer, max_tokens=40, overlap_tokens=10)

    for chunk in chunks:
        assert all(word.startswith(f"p{chunk.page}l") for word in chunk.content.split())
    assert {c.page for c in chunks} == {1, 2}
    # chunk_index is document-wide and contiguous
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_chunks_respect_token_budget_and_overlap(word_tokenizer):
    # 5-word lines; with max 40 a chunk holds 6 lines (30 words + 5 separators = 35).
    chunks = chunk_pages(
        [PageText(1, _lines(40))], word_tokenizer, max_tokens=40, overlap_tokens=10
    )
    assert len(chunks) > 1
    assert all(c.token_count <= 40 for c in chunks)

    for prev, nxt in itertools.pairwise(chunks):
        prev_lines, next_lines = prev.content.splitlines(), nxt.content.splitlines()
        overlap = [line for line in next_lines if line in prev_lines]
        # the next chunk starts with whole trailing lines of the previous one...
        assert overlap and next_lines[: len(overlap)] == prev_lines[-len(overlap) :]
        # ...within the overlap budget
        assert sum(len(line.split()) for line in overlap) <= 10


def test_no_content_is_lost_or_reordered(word_tokenizer):
    text = _lines(40)
    chunks = chunk_pages([PageText(1, text)], word_tokenizer, max_tokens=40, overlap_tokens=10)
    seen: list[str] = []
    for chunk in chunks:
        for line in chunk.content.splitlines():
            if line not in seen:
                seen.append(line)
    assert seen == text.splitlines()


def test_table_rows_are_never_split(word_tokenizer):
    rows = [f"Test{i} {i}.0 H g/dL 1.0-2.0" for i in range(100)]
    chunks = chunk_pages(
        [PageText(1, "\n".join(rows))], word_tokenizer, max_tokens=30, overlap_tokens=6
    )
    assert len(chunks) > 1
    for chunk in chunks:
        assert all(line in rows for line in chunk.content.splitlines())


def test_overlong_line_is_hard_split(word_tokenizer):
    long_line = " ".join(f"w{i}" for i in range(95))
    chunks = chunk_pages([PageText(1, long_line)], word_tokenizer, max_tokens=20, overlap_tokens=0)
    assert all(c.token_count <= 20 for c in chunks)
    assert " ".join(c.content for c in chunks).split() == long_line.split()


def test_whitespace_normalised_and_blank_pages_skipped(word_tokenizer):
    chunks = chunk_pages(
        [PageText(1, "  \n\t\n"), PageText(2, "Sodium     138   mmol/L\n\n")], word_tokenizer
    )
    assert len(chunks) == 1
    assert (chunks[0].page, chunks[0].content) == (2, "Sodium 138 mmol/L")


@pytest.mark.parametrize(("max_tokens", "overlap"), [(0, 0), (10, 10), (10, -1)])
def test_invalid_parameters_rejected(word_tokenizer, max_tokens, overlap):
    with pytest.raises(ValueError):
        chunk_pages([], word_tokenizer, max_tokens=max_tokens, overlap_tokens=overlap)


def test_budget_holds_with_real_tokenizer():
    """Same guarantees with tiktoken's cl100k_base (needs the BPE file, cached after first use)."""
    pytest.importorskip("tiktoken")
    from app.tokenizer import TiktokenTokenizer

    try:
        tokenizer = TiktokenTokenizer()
    except Exception as exc:  # offline and not cached
        pytest.skip(f"tiktoken encoding unavailable: {exc}")

    page = "\n".join(
        f"Glucose {i} mg/dL 70-99 fasting specimen, comment number {i}." for i in range(300)
    )
    chunks = chunk_pages(
        [PageText(1, page), PageText(2, page)], tokenizer, max_tokens=500, overlap_tokens=50
    )
    assert len(chunks) > 2
    assert all(c.token_count <= 500 for c in chunks)
    assert {c.page for c in chunks} == {1, 2}
