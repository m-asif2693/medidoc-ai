from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.helpers import WordTokenizer


@pytest.fixture
def word_tokenizer() -> WordTokenizer:
    return WordTokenizer()


@pytest.fixture
def mock_openai() -> MagicMock:
    """Stands in for openai.OpenAI; configure .chat.completions.create / .embeddings.create."""
    return MagicMock(name="OpenAI")
