"""Audit trail for PHI access: who, what action, which resource, from where, outcome.

Routes opt in with the `audited(...)` dependency. The middleware writes the row
*after* the handler runs, so the outcome (status code) is recorded too, including
404s, 422s and 500s, i.e. failed or probing access attempts.

Fail closed: if the audit row cannot be written, the response is replaced with a 500,
so the client never receives PHI that went unaudited. (For writes such as uploads the
change is already committed; the failure is logged at ERROR for alerting.)

Identity comes from headers set by the gateway (X-User-Id / X-User-Role) after it has
verified the user's JWT. The AI service is only reachable from the gateway (private
network); see the gateway README for the internal token that enforces this.
Direct calls (local development) are recorded as user "anonymous".
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import repository

logger = logging.getLogger(__name__)

USER_HEADER = "x-user-id"
ROLE_HEADER = "x-user-role"
_MAX_LEN = 128


@dataclass
class AuditEvent:
    action: str  # e.g. "document.view", "fhir.export", "chat.query"
    resource: str | None = None  # e.g. "document:<uuid>"; never PHI


@dataclass(frozen=True)
class Actor:
    user_id: str
    role: str
    ip: str | None


def audited(action: str, *, resource: str | None = None) -> Any:
    """Route dependency marking a request as audited.

    `resource` may reference path parameters, e.g. "document:{document_id}". Handlers
    can also set `event.resource` themselves once it is known (e.g. after an upload).
    """

    def dependency(request: Request) -> AuditEvent:
        event = AuditEvent(
            action=action,
            resource=resource.format(**request.path_params) if resource else None,
        )
        request.state.audit_event = event
        return event

    return Depends(dependency)


def actor_from_request(request: Request) -> Actor:
    user_id = (request.headers.get(USER_HEADER) or "anonymous")[:_MAX_LEN]
    role = (request.headers.get(ROLE_HEADER) or "unauthenticated")[:_MAX_LEN]
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    candidate = forwarded or (request.client.host if request.client else "")
    try:
        ip: str | None = str(ipaddress.ip_address(candidate))
    except ValueError:  # e.g. "testclient", garbage headers -> store NULL, don't fail
        ip = None
    return Actor(user_id=user_id, role=role, ip=ip)


async def _write(request: Request, status_code: int) -> None:
    event: AuditEvent | None = getattr(request.state, "audit_event", None)
    if event is None:
        return
    actor = actor_from_request(request)
    pool = request.app.state.services.pool

    def insert() -> None:
        with pool.connection() as conn:
            repository.insert_audit_log(
                conn,
                user_id=actor.user_id,
                role=actor.role,
                action=event.action,
                resource=event.resource,
                ip=actor.ip,
                status_code=status_code,
            )

    await run_in_threadpool(insert)


async def audit_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    try:
        response = await call_next(request)
    except Exception:
        # Unhandled error: still record the attempt (best effort), then re-raise.
        try:
            await _write(request, 500)
        except Exception:
            logger.exception("audit write failed")
        raise

    try:
        await _write(request, response.status_code)
    except Exception:
        event = getattr(request.state, "audit_event", None)
        logger.exception(
            "audit write failed; response withheld",
            extra={"action": event.action if event else None},
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "The request could not be audited, so it was not completed."},
        )
    return response
