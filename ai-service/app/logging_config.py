"""Structured (JSON) logging.

Convention: log *metadata* (ids, counts, timings, error types) via `extra=`, never
document text, LLM prompts/outputs, filenames or request bodies. As defence in depth,
the handler also runs PhiRedactingFilter over every record.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from .phi import PhiRedactingFilter

# Attributes every LogRecord has; anything else on the record came from `extra=`.
# (uvicorn adds `color_message`, a duplicate of msg with ANSI escapes.)
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "color_message",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            payload["exc"] = self.formatException(record.exc_info)
        elif record.exc_text:  # already formatted (and redacted) by PhiRedactingFilter
            payload["exc"] = record.exc_text
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    # Every record through this handler is scrubbed, whichever logger produced it.
    handler.addFilter(PhiRedactingFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Route uvicorn's loggers through the same handler; disable its access log
    # (our middleware logs requests without query strings).
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    # The OpenAI SDK and its HTTP stack log every request line at INFO; keep them quiet.
    # (openai 3.x ships on "httpx2"/"httpcore2" rather than httpx.)
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
