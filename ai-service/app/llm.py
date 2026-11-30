"""LLM client construction and OpenAI Structured Outputs helpers."""

from __future__ import annotations

import copy
from typing import Any

import openai
from openai import AzureOpenAI, OpenAI
from pydantic import BaseModel

from .config import Settings


def build_openai_client(settings: Settings) -> OpenAI:
    """Chat/extraction client. Groq, OpenAI and Azure OpenAI share one API surface, so
    swapping providers is configuration only; nothing downstream changes."""
    common: dict[str, Any] = {
        "timeout": settings.openai_timeout_seconds,
        "max_retries": settings.openai_max_retries,
    }
    if settings.llm_provider == "groq":
        assert settings.groq_api_key is not None  # enforced by Settings
        return OpenAI(
            api_key=settings.groq_api_key.get_secret_value(),
            base_url=settings.groq_base_url,
            **common,
        )
    assert settings.openai_api_key is not None  # enforced by Settings
    common["api_key"] = settings.openai_api_key.get_secret_value()
    if settings.llm_provider == "azure":
        # Azure OpenAI can be covered by Microsoft's BAA: the realistic production
        # choice for PHI. Model names become deployment names.
        if not settings.azure_openai_endpoint:
            raise ValueError("AZURE_OPENAI_ENDPOINT is required when LLM_PROVIDER=azure")
        return AzureOpenAI(
            azure_endpoint=settings.azure_openai_endpoint,
            api_version=settings.azure_openai_api_version,
            **common,
        )
    return OpenAI(**common)


def schema_rejection(exc: Exception) -> tuple[str, str] | None:
    """If the provider rejected the model's output for not matching the JSON Schema,
    return (reason, failed_output); otherwise None.

    OpenAI enforces strict schemas while decoding, so this never happens there. Groq
    validates *after* generation and answers 400 `json_validate_failed`, with the
    failed output attached: semantically the same as a Pydantic validation failure,
    so the caller can feed it back and retry instead of failing the request.
    """
    if not isinstance(exc, openai.BadRequestError):
        return None
    body = exc.body if isinstance(exc.body, dict) else {}
    body = body.get("error", body) if isinstance(body.get("error"), dict) else body
    if body.get("code") != "json_validate_failed" and "failed_generation" not in body:
        return None
    reason = str(body.get("message") or "output did not match the JSON schema")
    return reason, str(body.get("failed_generation") or "")


# Keywords removed from Pydantic's JSON Schema. Strict mode rejects `default`, and
# `format` support varies by model/version; Pydantic validators enforce both anyway.
_DROP_KEYWORDS = ("default", "format")


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Convert a Pydantic model's JSON Schema to the Structured Outputs "strict" dialect.

    Strict mode requires: every object lists *all* its properties in `required`
    (optionality is expressed as a union with null), `additionalProperties: false`,
    and no sibling keywords next to `$ref`.
    """
    schema = copy.deepcopy(model.model_json_schema())
    _make_strict(schema, root=schema)
    return schema


def response_format(model: type[BaseModel], name: str) -> dict[str, Any]:
    """`response_format` argument for chat.completions.create()."""
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "strict": True, "schema": strict_json_schema(model)},
    }


def _make_strict(node: Any, *, root: dict[str, Any]) -> None:
    if isinstance(node, list):
        for item in node:
            _make_strict(item, root=root)
        return
    if not isinstance(node, dict):
        return

    ref = node.get("$ref")
    if isinstance(ref, str) and len(node) > 1:
        # e.g. {"$ref": "#/$defs/X", "description": "..."} -> inline X's definition.
        resolved = _resolve_ref(root, ref)
        del node["$ref"]
        for key, value in copy.deepcopy(resolved).items():
            node.setdefault(key, value)

    for keyword in _DROP_KEYWORDS:
        node.pop(keyword, None)

    if node.get("type") == "object":
        properties = node.get("properties", {})
        node["required"] = list(properties)
        node["additionalProperties"] = False
        for sub in properties.values():
            _make_strict(sub, root=root)

    for key in ("items", "anyOf", "allOf", "oneOf", "prefixItems"):
        if key in node:
            _make_strict(node[key], root=root)
    for sub in node.get("$defs", {}).values():
        _make_strict(sub, root=root)


def _resolve_ref(root: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref!r}")
    target: Any = root
    for part in ref[2:].split("/"):
        target = target[part]
    return target
