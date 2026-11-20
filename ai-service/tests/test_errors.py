"""Provider failures are mapped to messages that say whether retrying can help."""

from __future__ import annotations

from types import SimpleNamespace

import openai
import pytest

from app.errors import UpstreamError


def _status_error(cls: type[openai.APIStatusError], status: int, body: dict) -> Exception:
    response = SimpleNamespace(status_code=status, headers={}, request=SimpleNamespace())
    return cls("provider error", response=response, body=body)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            # the exact body OpenAI returns when the account has no credits
            _status_error(
                openai.RateLimitError,
                429,
                {"type": "insufficient_quota", "code": "credit_balance_exhausted"},
            ),
            "no remaining credits",
        ),
        (
            _status_error(openai.RateLimitError, 429, {"type": "requests", "code": "rate_limit"}),
            "rate limit",
        ),
        (
            _status_error(openai.AuthenticationError, 401, {"code": "invalid_api_key"}),
            "rejected the API key",
        ),
        (RuntimeError("connection reset"), "Please retry"),
    ],
)
def test_provider_errors_explain_themselves(exc, expected):
    error = UpstreamError.from_provider(exc)
    assert error.status_code == 502
    assert expected in error.public_message
