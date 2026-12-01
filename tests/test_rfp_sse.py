"""SSE wire format for a registered HealthCore RFP ticket."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

os.environ.setdefault("TINYDB_PATH", str(Path(tempfile.mkdtemp()) / "tinydb.json"))
os.environ.setdefault("SECRET_KEY", "test-signing-secret")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
os.environ["RFP_SSE_KEEPALIVE_SECONDS"] = "0.2"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "services" / "api"))

import anyio
import httpx
import pytest
from sqlmodel import SQLModel, create_engine

import database
from main import app
from rfp_events import hub

FORMAL = """
REQUEST FOR PROPOSAL (RFP)
Issuing Organization: Meridian Manufacturing, Inc.
Proposal Due Date: August 23, 2026
Meridian Manufacturing operates an 800-employee manufacturing facility in Austin, Texas.
We are seeking a healthcare partner to provide on-site occupational health services and a corporate wellness program.
Vendor must be able to execute a Business Associate Agreement (BAA) in compliance with HIPAA.
"""

VENDOR = """
Subject: Modernize your EHR with MedFlow
Our unified EHR platform could replace your legacy systems.
Would you be open to a quick call to discuss?
"""

FIELDS = {
    "ticket_id",
    "rfp_id",
    "client_name",
    "client_country",
    "program_type",
    "status",
    "created_at",
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


pytestmark = pytest.mark.anyio


def _pdf(text: str) -> bytes:
    commands = ["BT /F1 10 Tf 36 760 Td"]
    for index, line in enumerate(text.splitlines()):
        if index:
            commands.append("0 -14 Td")
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"({safe}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _use_sqlite(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'rfp.db'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    previous = database._engine
    database._engine = engine
    return previous


async def _auth(client: httpx.AsyncClient) -> dict[str, str]:
    email = f"sse-{uuid.uuid4().hex}@healthcore.test"
    await client.post("/users", json={"email": email, "password": "correct-horse", "name": "SSE"})
    response = await client.post("/auth/login", json={"email": email, "password": "correct-horse"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _frames(body: str) -> list[dict]:
    found = []
    for block in body.split("\n\n"):
        if "event:" not in block:
            continue
        event_name = ""
        event_id = ""
        data_lines = []
        for line in block.splitlines():
            if line.startswith("id:"):
                event_id = line.split(":", 1)[1].strip()
            elif line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        found.append({"id": event_id, "event": event_name, "data": json.loads("\n".join(data_lines))})
    return found


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _upload(client: httpx.AsyncClient, headers: dict[str, str], name: str, text: str) -> str:
    created = await client.post(
        "/api/rfp/tickets",
        files={"file": (name, _pdf(text), "application/pdf")},
        headers=headers,
    )
    assert created.status_code == 202
    return created.json()["ticket_id"]


async def _read_stream(headers: dict[str, str], found: list[str], limit: int) -> None:
    """Read the ASGI stream directly. The HTTPX transport buffers until the body ends."""
    request_sent = False
    body = ""
    done = anyio.Event()

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await anyio.sleep_forever()

    async def send(message):
        nonlocal body
        if message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            body += chunk.decode() if isinstance(chunk, bytes) else chunk
            if body.count("event: rfp_ticket_created") >= limit:
                found.append(body)
                done.set()
        elif message["type"] == "http.response.start":
            found.append(f"status:{message['status']}")
            header_map = {
                key.decode().lower(): value.decode()
                for key, value in message.get("headers", [])
            }
            found.append(header_map.get("content-type", ""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.5"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/rfp/tickets/stream",
        "raw_path": b"/api/rfp/tickets/stream",
        "query_string": b"",
        "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
        "client": ("127.0.0.1", 123),
        "server": ("test", 80),
    }

    async with anyio.create_task_group() as group:
        group.start_soon(app, scope, receive, send)
        await done.wait()
        group.cancel_scope.cancel()


async def test_stream_rejects_a_missing_jwt() -> None:
    hub.reset()
    async with _client() as client:
        response = await client.get("/api/rfp/tickets/stream")
    assert response.status_code == 401
    assert "text/event-stream" not in response.headers.get("content-type", "")
    assert "rfp_ticket_created" not in response.text


def _event_body(parts: list[str]) -> str:
    return next(part for part in parts if "event:" in part)


async def _wait_until(predicate) -> None:
    for _ in range(50):
        if predicate():
            return
        await anyio.sleep(0.05)
    raise AssertionError("condition was not met")


async def test_valid_rfp_is_a_named_sse_event_and_a_pitch_is_not(tmp_path: Path) -> None:
    hub.reset()
    previous = _use_sqlite(tmp_path)
    created: list[str] = []
    try:
        async with _client() as client:
            headers = await _auth(client)
            found: list[str] = []

            async def upload_when_open() -> None:
                await _wait_until(lambda: hub.subscriber_count() >= 1)
                created.append(await _upload(client, headers, "request.pdf", FORMAL))

            async with anyio.create_task_group() as group:
                group.start_soon(upload_when_open)
                group.start_soon(_read_stream, headers, found, 1)

            assert "status:200" in found
            assert any("text/event-stream" in part for part in found)
            frames = _frames(_event_body(found))
            assert len(frames) == 1
            frame = frames[0]
            assert frame["event"] == "rfp_ticket_created"
            assert set(frame["data"]) == FIELDS
            assert frame["data"]["ticket_id"] == created[0]
            assert frame["data"]["status"] == "analyzing"
            assert frame["data"]["rfp_id"].startswith("HCR-")
            assert frame["data"]["client_name"] == "Meridian Manufacturing, Inc."
            assert frame["data"]["client_country"] == "US"
            assert frame["data"]["program_type"]
            assert frame["data"]["created_at"].endswith("Z")
            assert "event" not in frame["data"]
            assert "raw_pdf_path" not in json.dumps(frame["data"])

            quiet: list[str] = []

            async def upload_pitch() -> None:
                await _wait_until(lambda: hub.subscriber_count() >= 1)
                created.append(await _upload(client, headers, "pitch.pdf", VENDOR))
                await anyio.sleep(0.6)

            async with anyio.create_task_group() as group:
                async def stop_after_pitch() -> None:
                    await upload_pitch()
                    group.cancel_scope.cancel()

                group.start_soon(stop_after_pitch)
                group.start_soon(_read_stream, headers, quiet, 1)
            assert not any("event: rfp_ticket_created" in part for part in quiet)
    finally:
        database._engine = previous
        hub.reset()
        for ticket_id in created:
            (ROOT / "data" / "raw" / f"{ticket_id}.pdf").unlink(missing_ok=True)


async def test_reconnect_replays_only_tickets_missed_while_disconnected(tmp_path: Path) -> None:
    hub.reset()
    previous = _use_sqlite(tmp_path)
    created: list[str] = []
    try:
        async with _client() as client:
            headers = await _auth(client)
            found: list[str] = []

            async def upload_first() -> None:
                await _wait_until(lambda: hub.subscriber_count() >= 1)
                created.append(await _upload(client, headers, "first.pdf", FORMAL))

            async with anyio.create_task_group() as group:
                group.start_soon(upload_first)
                group.start_soon(_read_stream, headers, found, 1)
            seen = _frames(_event_body(found))
            assert seen[0]["data"]["ticket_id"] == created[0]
            last_id = seen[0]["id"]

            created.append(await _upload(client, headers, "second.pdf", FORMAL))
            assert hub.subscriber_count() == 0

            replay_headers = dict(headers)
            replay_headers["Last-Event-ID"] = last_id
            replay: list[str] = []
            await _read_stream(replay_headers, replay, 1)
            frames = _frames(_event_body(replay))
            assert [frame["data"]["ticket_id"] for frame in frames] == [created[1]]
            assert all(int(frame["id"]) > int(last_id) for frame in frames)
            assert frames[0]["event"] == "rfp_ticket_created"
            assert frames[0]["data"]["status"] == "analyzing"
    finally:
        database._engine = previous
        hub.reset()
        for ticket_id in created:
            (ROOT / "data" / "raw" / f"{ticket_id}.pdf").unlink(missing_ok=True)


async def test_two_dashboards_each_receive_the_same_ticket(tmp_path: Path) -> None:
    hub.reset()
    previous = _use_sqlite(tmp_path)
    created: list[str] = []
    try:
        async with _client() as client:
            headers = await _auth(client)
            left: list[str] = []
            right: list[str] = []

            async def upload_shared() -> None:
                await _wait_until(lambda: hub.subscriber_count() >= 2)
                created.append(await _upload(client, headers, "shared.pdf", FORMAL))

            async with anyio.create_task_group() as group:
                group.start_soon(upload_shared)
                group.start_soon(_read_stream, headers, left, 1)
                group.start_soon(_read_stream, headers, right, 1)
            assert _frames(_event_body(left))[0]["data"]["ticket_id"] == created[0]
            assert _frames(_event_body(right))[0]["data"]["ticket_id"] == created[0]
    finally:
        database._engine = previous
        hub.reset()
        for ticket_id in created:
            (ROOT / "data" / "raw" / f"{ticket_id}.pdf").unlink(missing_ok=True)
