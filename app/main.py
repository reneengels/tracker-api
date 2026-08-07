"""
File: main.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .core import (
    APIException,
    api_exception_handler,
    general_exception_handler,
    get_logger,
    setup_logging,
    validation_exception_handler,
)
from .routers import (
    admin_router,
    auth_router,
    health_router,
    task_router,
    ws_router,
)
from .services.event_bus import InMemoryEventBus, PostgresEventBus

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan.

    Args:
        app (FastAPI): The FastAPI application.

    Yields:
        None: Application startup and shutdown context.
    """
    setup_logging()
    logger.info(f"Starting {settings.APP_NAME!s} v{settings.APP_VERSION!s}")
    logger.info(f"Debug mode: {settings.DEBUG!s}")

    # Real-time fan-out (ticket 06): Postgres LISTEN/NOTIFY in production,
    # with a same-process fallback if Postgres isn't reachable at startup
    # (e.g. local dev without Docker running yet) — degraded (no fan-out
    # across replicas) but keeps the app booting instead of crashing.
    event_bus = PostgresEventBus(settings.effective_listen_database_url)
    try:
        await event_bus.start()
        logger.info("Event bus: connected to Postgres LISTEN/NOTIFY")
    except Exception as exc:  # deliberate best-effort fallback boundary
        # any connection-establishment failure (DNS,
        # refused, timeout, auth) should degrade gracefully, not crash
        # app startup — this is intentionally broad, not a swallowed bug.
        logger.warning(
            f"Event bus: Postgres unreachable ({exc!s}), "
            "falling back to in-memory (single-process) event bus"
        )
        event_bus = InMemoryEventBus()
    app.state.event_bus = event_bus

    try:
        yield
    finally:
        if isinstance(event_bus, PostgresEventBus):
            await event_bus.stop()
        logger.info("Shutting down...")


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
)

# Sane default so `EventBusDep` resolves even for test clients that build
# requests against `app` without running the ASGI lifespan protocol (e.g.
# `httpx.AsyncClient` + `ASGITransport` doesn't trigger it, unlike
# `TestClient`/a real server) — `lifespan()` replaces this with a real
# `PostgresEventBus` (or keeps this fallback) whenever it does run.
app.state.event_bus = InMemoryEventBus()

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Exception Handlers
app.add_exception_handler(APIException, api_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, general_exception_handler)

# Include routers
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(task_router)
app.include_router(admin_router)
app.include_router(ws_router)


@app.get("/")
def read_root() -> dict:
    """
    Root endpoint.

    Returns:
        dict: Application info.
    """
    return {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "message": "Hello, World!",
    }
