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


class ServiceUnavailableError(ServiceError):
    status_code = 503
    public_message = "A required service is unavailable."
