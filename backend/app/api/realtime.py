"""WebSocket real-time event stream."""

import asyncio

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.core.auth import Principal, get_websocket_principal
from app.core.dependencies import get_event_publisher
from app.core.exceptions import ApplicationError
from app.realtime.publisher import InMemoryEventPublisher

router = APIRouter(prefix="/events", tags=["realtime"])


@router.websocket("/stream")
async def event_stream(
    websocket: WebSocket,
    principal: Principal = Depends(get_websocket_principal),
) -> None:
    """Stream committed security events to a connected dashboard client."""

    protocol = "bearer" if websocket.headers.get("sec-websocket-protocol", "").split(",")[0].strip() == "bearer" else None
    await websocket.accept(subprotocol=protocol)
    publisher = get_event_publisher()
    queue = await publisher.subscribe(principal.property_ids)
    try:
        while True:
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=20)
            except asyncio.TimeoutError:
                payload = {"type": "heartbeat"}
            # Recheck expiration on idle connections as well as active streams.
            try:
                await get_websocket_principal(websocket)
            except ApplicationError:
                await websocket.close(code=1008)
                break
            await websocket.send_json(payload)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        await publisher.unsubscribe(queue)
