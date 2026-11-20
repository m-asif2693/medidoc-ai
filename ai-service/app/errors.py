"""Service errors mapped to HTTP responses.

`public_message` is what the client sees; it must never contain PHI or internals.
"""

from __future__ import annotations


class ServiceError(Exception):
    status_code = 500
    public_message = "Internal error"

    def __init__(self, public_message: str | None = None) -> None:
        if public_message is not None:
            self.public_message = public_message
        super().__init__(self.public_message)


class UnsupportedMediaTypeError(ServiceError):
    status_code = 415
    public_message = "Unsupported file type. Upload a PDF, PNG or JPEG."


class DocumentTooLargeError(ServiceError):
    status_code = 413
    public_message = "File is too large."


class UnreadableDocumentError(ServiceError):
    status_code = 422
    public_message = "The document could not be read."


class UnauthorizedError(ServiceError):
    status_code = 401
    public_message = "Missing or invalid internal service token."


class NotFoundError(ServiceError):
    status_code = 404
    public_message = "Not found."


class ConflictError(ServiceError):
    status_code = 409
    public_message = "Conflict."


class UpstreamError(ServiceError):
    status_code = 502
    public_message = "The AI provider request failed. Please retry."

    @classmethod
    def from_provider(cls, exc: Exception) -> UpstreamError:
        """Say *why* the provider failed when retrying can't help (bad key, no quota)."""
        import openai  # local import keeps this module dependency-free

        if isinstance(exc, openai.AuthenticationError):
            return cls("The AI provider rejected the API key. Check OPENAI_API_KEY.")
        if isinstance(exc, openai.RateLimitError):
            body = exc.body if isinstance(exc.body, dict) else {}
            if body.get("type") == "insufficient_quota" or body.get("code") == "insufficient_quota":
                return cls("The AI provider account has no remaining credits or quota.")
            return cls("The AI provider rate limit was hit. Please retry shortly.")
        return cls()


class ServiceUnavailableError(ServiceError):
    status_code = 503
    public_message = "A required service is unavailable."
