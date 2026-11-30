"""FastAPI application factory.

Run locally:  uvicorn app.main:app --reload --port 8000   (from ai-service/)
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from . import __version__
from .api import public_router, router
from .audit import audit_middleware
from .config import get_settings
from .errors import ServiceError
from .logging_config import configure_logging
from .services import Services, build_services

logger = logging.getLogger("medidoc")


def _default_services() -> Services:
    settings = get_settings()
    configure_logging(settings.log_level)
    return build_services(settings)


def create_app(services_factory: Callable[[], Services] = _default_services) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services = services_factory()
        app.state.services = services
        logger.info(
            "ai-service started",
            extra={
                "version": __version__,
                "ocr_provider": services.ocr.name,
                "llm_provider": services.settings.llm_provider,
                "chat_model": services.settings.chat_model,
                "embedder": services.embedder.name,
                "embedding_dimensions": services.embedder.dimensions,
            },
        )
        try:
            yield
        finally:
            services.close()

    app = FastAPI(
        title="MediDoc AI Service",
        version=__version__,
        description=(
            "OCR + structured extraction + hybrid RAG over clinical documents. "
            "Internal service: in the full stack it is only reachable via the gateway. "
            "Use synthetic data only."
        ),
        lifespan=lifespan,
    )

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.public_message})

    # Middleware added later wraps the ones added earlier, so the access log (below)
    # is outermost and also sees a 500 produced by a failed audit write.
    app.middleware("http")(audit_middleware)

    @app.middleware("http")
    async def _access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = request_id
            return response
        finally:
            # Path only (ids are UUIDs, not PHI); no query string, no body.
            logger.info(
                "request",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                },
            )

    app.include_router(public_router)
    app.include_router(router)
    return app


app = create_app()
