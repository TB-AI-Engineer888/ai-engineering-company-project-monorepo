"""WebSocket contract for the compliance assistant.

From services/api:

    uv run pytest ../../tests/test_chat_ws.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "services"
API = SERVICES / "api"
for _path in (str(ROOT), str(SERVICES), str(API)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("SECRET_KEY", "websocket-chat-test")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
os.environ["TINYDB_PATH"] = str(Path(tempfile.gettempdir()) / "healthcore-chat-ws-test.json")

import database
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

database._tinydb = None
Path(os.environ["TINYDB_PATH"]).unlink(missing_ok=True)

from security import create_access_token
from support_agent.chat import hub
from support_agent.router import agent_router
from users import Role, create_user

app = FastAPI()
app.include_router(agent_router)

STAFF = create_user("compliance.staff@healthcore.test", "correct-horse", Role.user)
TOKEN = create_access_token(STAFF["id"])
SESSION = "chat_0076"


def _url(session_id: str = SESSION, token: str | None = TOKEN) -> str:
    if token is None:
        return f"/agent/chat/ws?session_id={session_id}"
    return f"/agent/chat/ws?token={token}&session_id={session_id}"


def _collect(ws, stop: set[str]) -> list[dict]:
    events = []
    while True:
        event = ws.receive_json()
        events.append(event)
        if event["event"] in stop:
            return events


def setup_function() -> None:
    hub.reset()


def test_first_frame_auth_is_accepted() -> None:
    hub.producer = lambda question, thread_id, cancel, emit: emit("Under")
    with TestClient(app) as client:
        with client.websocket_connect("/agent/chat/ws") as ws:
            ws.send_json({"event": "auth", "data": {"token": TOKEN, "session_id": "chat_auth"}})
            snapshot = ws.receive_json()
    assert snapshot["event"] == "session_snapshot"
    assert snapshot["data"]["session_id"] == "chat_auth"


def test_missing_token_closes_before_any_chat_event() -> None:
    with TestClient(app) as client:
        with client.websocket_connect(_url(token=None)) as ws:
            with __import__("pytest").raises(WebSocketDisconnect):
                ws.receive_json()


def test_named_events_stream_and_two_dashboards_share_one_generation() -> None:
    calls: list[str] = []

    def producer(question: str, thread_id: str, cancel, emit) -> None:
        calls.append(question)
        assert thread_id == SESSION
        emit("Under")
        emit(" UK GDPR")

    hub.producer = producer
    with TestClient(app) as client:
        with client.websocket_connect(_url()) as first, client.websocket_connect(_url()) as second:
            assert first.receive_json()["event"] == "session_snapshot"
            assert second.receive_json()["event"] == "session_snapshot"
            found: list[dict] = []

            def read_second() -> None:
                found.extend(_collect(second, {"generation_completed"}))

            reader = threading.Thread(target=read_second)
            reader.start()
            first.send_json(
                {"event": "user_message", "data": {"session_id": SESSION, "text": "Which regime applies?"}}
            )
            primary = _collect(first, {"generation_completed"})
            reader.join(timeout=3)

    assert calls == ["Which regime applies?"]
    for events in (primary, found):
        names = [item["event"] for item in events]
        assert names[0] == "user_message"
        assert "token_chunk" in names
        assert names[-1] == "generation_completed"
        chunks = [item for item in events if item["event"] == "token_chunk"]
        assert chunks[0]["data"] == {"session_id": SESSION, "token": "Under", "sequence": 1}
        assert chunks[1]["data"]["token"] == " UK GDPR"
        assert chunks[1]["data"]["sequence"] == 2
        completed = events[-1]["data"]
        assert completed["session_id"] == SESSION
        assert completed["message_id"].startswith("msg_")
        assert "patient" not in str(events).lower()


def test_interrupt_stops_later_tokens_and_keeps_the_partial_reply() -> None:
    def producer(question: str, thread_id: str, cancel, emit) -> None:
        emit("Under")
        if question.startswith("wait"):
            emit(" GDPR")
            return
        time.sleep(0.2)
        if cancel.is_set() or not emit(" LATE"):
            return

    hub.producer = producer
    with TestClient(app) as client:
        with client.websocket_connect(_url()) as ws:
            assert ws.receive_json()["event"] == "session_snapshot"
            ws.send_json({"event": "user_message", "data": {"session_id": SESSION, "text": "Start HIPAA"}})
            first = ws.receive_json()
            assert first["event"] == "user_message"
            chunk = ws.receive_json()
            assert chunk["data"]["token"] == "Under"
            ws.send_json(
                {
                    "event": "interrupt_requested",
                    "data": {"session_id": SESSION, "new_input": "wait, my question was about UK GDPR"},
                }
            )
            seen = []
            while True:
                event = ws.receive_json()
                seen.append(event)
                if event["event"] == "generation_completed":
                    break
            names = [item["event"] for item in seen]
            assert "generation_interrupted" in names
            assert "LATE" not in str(seen)
            interrupted = next(item for item in seen if item["event"] == "generation_interrupted")
            assert interrupted["data"]["status"] == "interrupted"
            assert interrupted["data"]["message_id"].startswith("msg_")
            follow = [item for item in seen if item["event"] == "user_message"]
            assert follow[-1]["data"]["text"] == "wait, my question was about UK GDPR"
    session = hub.open_session(SESSION, str(STAFF["uuid"]))
    assert session is not None
    kept = [(item.role, item.text, item.status) for item in session.messages]
    assert ("assistant", "Under", "interrupted") in kept
    assert ("assistant", "Under GDPR", "complete") in kept
    assert all(item.text != "Under LATE" for item in session.messages)


def test_reconnect_restores_the_same_thread() -> None:
    def producer(question: str, thread_id: str, cancel, emit) -> None:
        emit("Under")
        emit(" UK GDPR")

    hub.producer = producer
    with TestClient(app) as client:
        with client.websocket_connect(_url()) as ws:
            ws.receive_json()
            ws.send_json({"event": "user_message", "data": {"session_id": SESSION, "text": "Which regime applies?"}})
            _collect(ws, {"generation_completed"})
        with client.websocket_connect(_url()) as again:
            snapshot = again.receive_json()
    assert snapshot["event"] == "session_snapshot"
    assert snapshot["data"]["session_id"] == SESSION
    messages = snapshot["data"]["messages"]
    assert messages[0]["role"] == "user"
    assert messages[0]["text"] == "Which regime applies?"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["text"] == "Under UK GDPR"
    assert messages[1]["status"] == "complete"
