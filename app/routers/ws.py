"""
File: ws.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.core.security import InvalidTokenError, TokenType, decode_token
from app.services.event_bus import EventBus

router = APIRouter()


def get_event_bus_ws(websocket: WebSocket) -> EventBus:
    """
    Resolve the app-wide event bus for a WebSocket connection.

    A separate function from `app.dependecies.get_event_bus` only
    because FastAPI resolves a WebSocket route's dependencies against
    `WebSocket`, not `Request` — both ultimately read the same
    `app.state.event_bus` set in `app.main`'s lifespan, and both are
    swappable independently via `app.dependency_overrides` in tests.

    Args:
        websocket: The upgrading connection.

    Returns:
        EventBus: The app-wide event bus instance.
    """
    return websocket.app.state.event_bus


EventBusWsDep = Annotated[EventBus, Depends(get_event_bus_ws)]


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket, event_bus: EventBusWsDep, token: str = ""
) -> None:
    """
    Real-time event fan-out (ticket 06): status transitions and comments.

    Browsers can't set custom headers during the WebSocket handshake, so
    the access token travels as a query parameter (`?token=...`) instead
    of the `Authorization` header REST uses — the same JWT verification
    runs underneath. This ticket does not filter events per-connection
    (that relevance filtering, for the future "Fila de Avaliação" view,
    is ticket 11's job) — every connected client receives every event,
    and the client reconciles via query invalidation/refetch.

    Args:
        websocket: The upgrading connection.
        event_bus: The app-wide event bus.
        token: Access token passed as a query parameter.
    """
    try:
        decode_token(token, TokenType.ACCESS)
    except InvalidTokenError:
        await websocket.close(code=1008)  # policy violation
        return

    await websocket.accept()
    queue = event_bus.subscribe()
    try:
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        event_bus.unsubscribe(queue)
