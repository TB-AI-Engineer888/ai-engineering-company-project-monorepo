"""Optional token sink for one support-agent turn.

The request/response path leaves this unset. The WebSocket path sets it so
tokens leave the generate node while the model is still producing them.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Callable

_hook: ContextVar[StreamHook | None] = ContextVar("support_stream_hook", default=None)


class StreamHook:
    def __init__(self, cancel, sink: Callable[[str], bool]) -> None:
        self.cancel = cancel
        self.sink = sink
        self.text = ""

    def stopped(self) -> bool:
        return self.cancel is not None and self.cancel.is_set()

    def emit(self, token: str) -> bool:
        if self.stopped():
            return False
        if not token:
            return True
        delivered = self.sink(token)
        if delivered is False:
            return False
        self.text += token
        return True


def current_hook() -> StreamHook | None:
    return _hook.get()


def bind_hook(hook: StreamHook):
    return _hook.set(hook)


def reset_hook(token) -> None:
    _hook.reset(token)


def split_tokens(text: str) -> list[str]:
    return re.findall(r"\s+|\S+", text)
