"""SSE fan-out for a HealthCore RFP ticket that has just entered as analyzing."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class EventStreamResponse(StreamingResponse):
    """Send the stream without waiting on the ASGI disconnect channel.

    httpx and the test client omit ``asgi.spec_version``. Starlette then
    blocks that channel, and the first chunk never leaves the server.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.stream_response(send)

EVENT_NAME = "rfp_ticket_created"
_REPLAY_LIMIT = 200
_PAYLOAD_FIELDS = (
    "ticket_id",
    "rfp_id",
    "client_name",
    "client_country",
    "program_type",
    "status",
    "created_at",
)


def _utc_z(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def keepalive_seconds() -> float:
    raw = os.environ.get("RFP_SSE_KEEPALIVE_SECONDS", "15")
    try:
        return max(0.05, float(raw))
    except ValueError:
        return 15.0


def format_sse(event_id: int, data: dict[str, Any]) -> str:
    payload = json.dumps(data, separators=(",", ":"))
    return f"id: {event_id}\nevent: {EVENT_NAME}\ndata: {payload}\n\n"


class TicketEventHub:
    """One queue per dashboard connection. A short log replays missed ids."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._events: list[dict[str, Any]] = []
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def reset(self) -> None:
        with self._lock:
            self._next_id = 1
            self._events.clear()
            self._subscribers.clear()

    def publish(self, data: dict[str, Any]) -> dict[str, Any]:
        event = {"id": 0, "data": data}
        with self._lock:
            event = {"id": self._next_id, "data": data}
            self._next_id += 1
            self._events.append(event)
            if len(self._events) > _REPLAY_LIMIT:
                del self._events[: len(self._events) - _REPLAY_LIMIT]
            targets = list(self._subscribers)
        for loop, queue in targets:
            loop.call_soon_threadsafe(queue.put_nowait, event)
        return event

    def open(
        self,
        last_event_id: str | None,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue,
    ) -> tuple[list[dict[str, Any]], bool]:
        gap = False
        replay: list[dict[str, Any]] = []
        with self._lock:
            if last_event_id:
                try:
                    last = int(last_event_id)
                except ValueError:
                    last = None
                if last is not None:
                    ids = [item["id"] for item in self._events]
                    if ids and last < ids[0] - 1:
                        gap = True
                    replay = [item for item in self._events if item["id"] > last]
            self._subscribers.append((loop, queue))
        return replay, gap

    def close(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [item for item in self._subscribers if item[1] is not queue]


hub = TicketEventHub()


def publish_registered_rfp(ticket: Any, metadata: dict[str, Any]) -> dict[str, Any]:
    """Notify after a document is classified as an RFP. Status is still the entry status."""
    data = {
        "ticket_id": ticket.ticket_id,
        "rfp_id": ticket.rfp_id,
        "client_name": metadata.get("client_name"),
        "client_country": metadata.get("client_country"),
        "program_type": metadata.get("program_type"),
        "status": "analyzing",
        "created_at": _utc_z(ticket.created_at),
    }
    return hub.publish({key: data[key] for key in _PAYLOAD_FIELDS})


def open_ticket_stream(request: Request) -> StreamingResponse:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    replay, gap = hub.open(request.headers.get("last-event-id"), loop, queue)

    async def generate():
        try:
            yield ": keep-alive\n\n"
            for event in replay:
                yield format_sse(event["id"], event["data"])
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds())
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield format_sse(event["id"], event["data"])
        finally:
            hub.close(queue)

    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    if gap:
        headers["X-SSE-Gap"] = "true"
    return EventStreamResponse(generate(), media_type="text/event-stream", headers=headers)
