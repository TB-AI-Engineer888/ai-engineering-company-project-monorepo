"""WebSocket channel for the existing support agent.

One in-memory bus per chat session. The agent publishes tokens. Each open
dashboard on that session has its own queue. LangGraph interrupt() is not
used to stop a reply.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import WebSocket, WebSocketDisconnect

from support_agent.stream_hook import StreamHook, bind_hook, reset_hook, split_tokens

AGENT_ID = "compliance_assistant"
Cancel = threading.Event
Emit = Callable[[str], bool]
Producer = Callable[[str, str, Cancel, Emit], None]


def _utc_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _message_id(number: int) -> str:
    return f"msg_{number:04d}"


@dataclass
class ChatMessage:
    message_id: str
    role: str
    text: str
    status: str

    def as_dict(self) -> dict[str, str]:
        return {
            "message_id": self.message_id,
            "role": self.role,
            "text": self.text,
            "status": self.status,
        }


@dataclass
class ChatSession:
    session_id: str
    user_id: str
    created_at: str
    agent_id: str = AGENT_ID
    status: str = "active"
    thread_id: str = ""
    messages: list[ChatMessage] = field(default_factory=list)
    sequence: int = 0
    generation_id: int = 0
    cancel: Cancel | None = None
    done: threading.Event | None = None
    _next_message: int = 1

    def __post_init__(self) -> None:
        if not self.thread_id:
            self.thread_id = self.session_id


def staff_from_token(token: str) -> str | None:
    from security import InvalidToken, decode_access_token
    from users import get_user_by_id

    if not token:
        return None
    try:
        user_id = decode_access_token(token)
    except (InvalidToken, ValueError):
        return None
    user = get_user_by_id(user_id)
    if user is None or not user.get("is_active", False):
        return None
    staff = user.get("uuid") or user_id
    return str(staff)


def agent_producer(question: str, thread_id: str, cancel: Cancel, emit: Emit) -> None:
    """Run the existing agent. Tokens publish while generation is still going."""
    from support_agent.graph import run_support_agent

    hook = StreamHook(cancel, emit)
    token = bind_hook(hook)
    try:
        result = run_support_agent(question, session_id=thread_id, thread_id=thread_id)
    finally:
        reset_hook(token)
    if cancel.is_set():
        return
    answer = str(result.get("answer") or "")
    if not answer.startswith(hook.text):
        return
    rest = answer[len(hook.text) :]
    for piece in split_tokens(rest):
        if cancel.is_set() or not emit(piece):
            return


def _checkpoint_messages(thread_id: str) -> list[ChatMessage]:
    try:
        from support_agent.graph import support_graph

        state = support_graph.get_state({"configurable": {"thread_id": thread_id}})
    except Exception:
        return []
    values = getattr(state, "values", None) or {}
    question = str(values.get("question") or "").strip()
    answer = str(values.get("answer") or "").strip()
    rows: list[ChatMessage] = []
    number = 1
    if question:
        rows.append(ChatMessage(_message_id(number), "user", question, "complete"))
        number += 1
    if answer:
        rows.append(ChatMessage(_message_id(number), "assistant", answer, "complete"))
    return rows


class ChatHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ChatSession] = {}
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}
        self.producer: Producer = agent_producer

    def reset(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                if session.cancel is not None:
                    session.cancel.set()
            self._sessions.clear()
            self._subscribers.clear()
        self.producer = agent_producer

    def open_session(self, session_id: str, user_id: str) -> ChatSession | None:
        with self._lock:
            current = self._sessions.get(session_id)
            if current is None:
                current = ChatSession(session_id=session_id, user_id=user_id, created_at=_utc_z())
                seeded = _checkpoint_messages(session_id)
                if seeded:
                    current.messages = seeded
                    current._next_message = len(seeded) + 1
                self._sessions[session_id] = current
            elif current.user_id != user_id:
                return None
            return current

    def subscribe(self, session_id: str, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.setdefault(session_id, []).append((loop, queue))

    def unsubscribe(self, session_id: str, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers[session_id] = [
                item for item in self._subscribers.get(session_id, []) if item[1] is not queue
            ]

    def subscriber_count(self, session_id: str) -> int:
        with self._lock:
            return len(self._subscribers.get(session_id, []))

    def snapshot(self, session: ChatSession) -> dict[str, Any]:
        with self._lock:
            messages = [item.as_dict() for item in session.messages]
            session_id = session.session_id
        return {"event": "session_snapshot", "data": {"session_id": session_id, "messages": messages}}

    def publish(self, session_id: str, event: str, data: dict[str, Any]) -> dict[str, Any]:
        message = {"event": event, "data": data}
        with self._lock:
            targets = list(self._subscribers.get(session_id, []))
        for loop, queue in targets:
            loop.call_soon_threadsafe(queue.put_nowait, message)
        return message

    def receive(self, session: ChatSession, payload: dict[str, Any]) -> None:
        event = str(payload.get("event") or "")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        if event == "user_message":
            text = str(data.get("text") or "").strip()
            if not text:
                return
            if session.cancel is not None:
                self.receive(session, {"event": "interrupt_requested", "data": {"new_input": text}})
                return
            self._begin_turn(session, text)
            return
        if event == "interrupt_requested":
            new_input = str(data.get("new_input") or "").strip()
            self.publish(
                session.session_id,
                "interrupt_requested",
                {"session_id": session.session_id, "new_input": new_input},
            )
            done = session.done
            self._stop(session)
            if done is not None:
                done.wait(timeout=3)
            if new_input:
                self._begin_turn(session, new_input)

    def _stop(self, session: ChatSession) -> None:
        with self._lock:
            if session.cancel is not None:
                session.cancel.set()

    def _begin_turn(self, session: ChatSession, text: str) -> None:
        from support_agent.harness import log_decision
        from support_agent.rate_limit import query_limiter

        if not query_limiter.allow(session.user_id):
            log_decision(session.session_id, "refused", "rate_limit")
            with self._lock:
                user = ChatMessage(_message_id(session._next_message), "user", text, "complete")
                session._next_message += 1
                reply = "Too many agent requests. Wait and try again."
                assistant = ChatMessage(_message_id(session._next_message), "assistant", reply, "complete")
                session._next_message += 1
                session.messages.extend((user, assistant))
                session.sequence += 1
                sequence = session.sequence
                session_id = session.session_id
                message_id = assistant.message_id
            self.publish(session_id, "user_message", {"session_id": session_id, "text": text})
            self.publish(
                session_id,
                "token_chunk",
                {"session_id": session_id, "token": reply, "sequence": sequence},
            )
            self.publish(
                session_id,
                "generation_completed",
                {"session_id": session_id, "message_id": message_id},
            )
            return
        with self._lock:
            if session.cancel is not None:
                session.cancel.set()
            session.generation_id += 1
            generation_id = session.generation_id
            cancel = threading.Event()
            done = threading.Event()
            session.cancel = cancel
            session.done = done
            session.status = "active"
            user = ChatMessage(_message_id(session._next_message), "user", text, "complete")
            session._next_message += 1
            assistant = ChatMessage(_message_id(session._next_message), "assistant", "", "streaming")
            session._next_message += 1
            session.messages.append(user)
            session.messages.append(assistant)
            session_id = session.session_id
            thread_id = session.thread_id
        self.publish(session_id, "user_message", {"session_id": session_id, "text": text})

        def emit(token: str) -> bool:
            with self._lock:
                if session.generation_id != generation_id or cancel.is_set():
                    return False
                assistant.text += token
                session.sequence += 1
                sequence = session.sequence
                message = {
                    "event": "token_chunk",
                    "data": {"session_id": session_id, "token": token, "sequence": sequence},
                }
                targets = list(self._subscribers.get(session_id, []))
            for loop, queue in targets:
                loop.call_soon_threadsafe(queue.put_nowait, message)
            return True

        def run() -> None:
            try:
                self.producer(text, thread_id, cancel, emit)
            finally:
                with self._lock:
                    current = session.generation_id == generation_id
                    if cancel.is_set():
                        assistant.status = "interrupted"
                        if current:
                            session.status = "interrupted"
                    elif assistant.status == "streaming":
                        assistant.status = "complete"
                        if current:
                            session.status = "active"
                    message_id = assistant.message_id
                    status = assistant.status
                if status == "interrupted":
                    self.publish(
                        session_id,
                        "generation_interrupted",
                        {"session_id": session_id, "message_id": message_id, "status": "interrupted"},
                    )
                elif status == "complete":
                    self.publish(
                        session_id,
                        "generation_completed",
                        {"session_id": session_id, "message_id": message_id},
                    )
                with self._lock:
                    if session.generation_id == generation_id:
                        session.cancel = None
                done.set()

        threading.Thread(target=run, name=f"chat-{session_id}-{generation_id}", daemon=True).start()


hub = ChatHub()


async def _send_loop(websocket: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        message = await queue.get()
        await websocket.send_json(message)


async def handle_chat_socket(websocket: WebSocket) -> None:
    await websocket.accept()
    token = websocket.query_params.get("token") or ""
    session_id = websocket.query_params.get("session_id") or ""
    if not token:
        try:
            first = await asyncio.wait_for(websocket.receive_json(), timeout=5)
        except Exception:
            await websocket.close(code=1008)
            return
        if not isinstance(first, dict) or first.get("event") != "auth":
            await websocket.close(code=1008)
            return
        data = first.get("data") if isinstance(first.get("data"), dict) else {}
        token = str(data.get("token") or "")
        session_id = session_id or str(data.get("session_id") or "")
    staff = staff_from_token(token)
    if staff is None or not session_id.strip():
        await websocket.close(code=1008)
        return
    session = hub.open_session(session_id.strip(), staff)
    if session is None:
        await websocket.close(code=1008)
        return
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    hub.subscribe(session.session_id, loop, queue)
    await queue.put(hub.snapshot(session))
    sender = asyncio.create_task(_send_loop(websocket, queue))
    try:
        while True:
            incoming = await websocket.receive_json()
            if isinstance(incoming, dict):
                hub.receive(session, incoming)
    except WebSocketDisconnect:
        return
    finally:
        sender.cancel()
        hub.unsubscribe(session.session_id, queue)


def new_session_id() -> str:
    return f"chat_{uuid.uuid4().hex[:8]}"
