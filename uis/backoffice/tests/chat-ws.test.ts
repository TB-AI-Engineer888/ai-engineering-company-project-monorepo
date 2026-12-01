import { applyChatEvent, backoffDelay, chatSocketUrl, watchChat, type ChatState } from "../src/lib/chat-ws";

const empty: ChatState = { messages: [], lastSequence: 0 };

test("backoff grows and then stays at 30 seconds", () => {
  expect(backoffDelay(0)).toBe(1000);
  expect(backoffDelay(1)).toBe(2000);
  expect(backoffDelay(2)).toBe(4000);
  expect(backoffDelay(8)).toBe(30000);
});

test("socket url carries the staff token and the same session id", () => {
  const url = new URL(chatSocketUrl("http://127.0.0.1:43180", "staff-token", "chat_0076"));
  expect(url.protocol).toBe("ws:");
  expect(url.pathname).toBe("/agent/chat/ws");
  expect(url.searchParams.get("token")).toBe("staff-token");
  expect(url.searchParams.get("session_id")).toBe("chat_0076");
});

test("tokens append once and an interrupt keeps the partial reply", () => {
  let state = applyChatEvent(empty, { event: "user_message", data: { text: "Which regime applies?" } });
  state = applyChatEvent(state, { event: "token_chunk", data: { token: "Under", sequence: 1 } });
  state = applyChatEvent(state, { event: "token_chunk", data: { token: "Under", sequence: 1 } });
  state = applyChatEvent(state, { event: "token_chunk", data: { token: " UK", sequence: 2 } });
  state = applyChatEvent(state, {
    event: "generation_interrupted",
    data: { message_id: "msg_0002", status: "interrupted" },
  });
  expect(state.messages.map((row) => [row.role, row.text, row.status])).toEqual([
    ["user", "Which regime applies?", "complete"],
    ["assistant", "Under UK", "interrupted"],
  ]);
  state = applyChatEvent(state, { event: "user_message", data: { text: "UK GDPR instead" } });
  expect(state.messages).toHaveLength(4);
  expect(state.messages[2].text).toBe("UK GDPR instead");
  expect(state.messages[3].status).toBe("streaming");
  expect(state.messages[1].status).toBe("interrupted");
});

test("a snapshot replaces the thread instead of duplicating it", () => {
  const live = applyChatEvent(empty, { event: "user_message", data: { text: "Which regime applies?" } });
  const restored = applyChatEvent(live, {
    event: "session_snapshot",
    data: {
      session_id: "chat_0076",
      messages: [
        { message_id: "msg_0001", role: "user", text: "Which regime applies?", status: "complete" },
        { message_id: "msg_0002", role: "assistant", text: "Under", status: "interrupted" },
      ],
    },
  });
  expect(restored.messages).toHaveLength(2);
  expect(restored.messages[1].status).toBe("interrupted");
  expect(restored.lastSequence).toBe(0);
});

test("a dropped socket waits longer on the next failure and keeps the session url", async () => {
  const delays: number[] = [];
  let opened = 0;
  const sockets: Array<{ onclose: ((event: CloseEvent) => void) | null; onerror: ((event: Event) => void) | null; onmessage: ((event: MessageEvent) => void) | null; close: () => void }> = [];
  const controller = new AbortController();
  const pending = watchChat({
    url: chatSocketUrl("http://127.0.0.1:43180", "staff-token", "chat_0076"),
    signal: controller.signal,
    onEvent: () => undefined,
    sleep: async (ms) => {
      delays.push(ms);
    },
    socketFactory: () => {
      opened += 1;
      const socket = {
        onclose: null as ((event: CloseEvent) => void) | null,
        onerror: null as ((event: Event) => void) | null,
        onmessage: null as ((event: MessageEvent) => void) | null,
        close: () => undefined,
      };
      sockets.push(socket);
      queueMicrotask(() => socket.onerror?.(new Event("error")));
      queueMicrotask(() => socket.onclose?.({} as CloseEvent));
      if (opened === 3) controller.abort();
      return socket as unknown as WebSocket;
    },
  });
  await pending;
  expect(opened).toBeGreaterThanOrEqual(2);
  expect(delays[0]).toBe(1000);
  expect(delays[1]).toBe(2000);
});
