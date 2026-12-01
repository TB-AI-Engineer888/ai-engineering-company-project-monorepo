export const CHAT_SESSION_KEY = "healthcore.chat.session";

export type ChatMessage = {
  message_id: string;
  role: "user" | "assistant";
  text: string;
  status: "complete" | "interrupted" | "streaming";
};

export type ChatState = {
  messages: ChatMessage[];
  lastSequence: number;
};

export type ChatEvent = {
  event: string;
  data: {
    session_id?: string;
    token?: string;
    sequence?: number;
    text?: string;
    message_id?: string;
    status?: string;
    messages?: ChatMessage[];
    new_input?: string;
  };
};

export function backoffDelay(attempt: number): number {
  return Math.min(30_000, 1_000 * 2 ** attempt);
}

export function chatSocketUrl(origin: string, token: string, sessionId: string): string {
  const url = new URL("/agent/chat/ws", origin);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.searchParams.set("token", token);
  url.searchParams.set("session_id", sessionId);
  return url.toString();
}

function asMessage(value: ChatMessage): ChatMessage {
  const status = value.status === "interrupted" || value.status === "streaming" ? value.status : "complete";
  const role = value.role === "assistant" ? "assistant" : "user";
  return {
    message_id: String(value.message_id ?? ""),
    role,
    text: String(value.text ?? ""),
    status,
  };
}

function streamingIndex(messages: ChatMessage[]): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant" && messages[index].status === "streaming") return index;
  }
  return -1;
}

export function applyChatEvent(state: ChatState, event: ChatEvent): ChatState {
  if (event.event === "session_snapshot") {
    const incoming = Array.isArray(event.data.messages) ? event.data.messages.map(asMessage) : [];
    return { messages: incoming, lastSequence: 0 };
  }
  if (event.event === "user_message") {
    const text = String(event.data.text ?? "");
    const last = state.messages[state.messages.length - 1];
    const previous = state.messages[state.messages.length - 2];
    if (previous?.role === "user" && previous.text === text && last?.status === "streaming") {
      return state;
    }
    const user: ChatMessage = {
      message_id: `user-${state.messages.length + 1}`,
      role: "user",
      text,
      status: "complete",
    };
    const assistant: ChatMessage = {
      message_id: `assistant-${state.messages.length + 2}`,
      role: "assistant",
      text: "",
      status: "streaming",
    };
    return { messages: [...state.messages, user, assistant], lastSequence: 0 };
  }
  if (event.event === "token_chunk") {
    const sequence = Number(event.data.sequence ?? 0);
    if (!Number.isFinite(sequence) || sequence <= state.lastSequence) return state;
    const index = streamingIndex(state.messages);
    if (index < 0) return state;
    const messages = state.messages.map((row, rowIndex) =>
      rowIndex === index ? { ...row, text: row.text + String(event.data.token ?? "") } : row,
    );
    return { messages, lastSequence: sequence };
  }
  if (event.event === "generation_interrupted" || event.event === "generation_completed") {
    const status = event.event === "generation_interrupted" ? "interrupted" : "complete";
    const messageId = String(event.data.message_id ?? "");
    const fallback = streamingIndex(state.messages);
    const messages = state.messages.map((row, index) => {
      const named = messageId && row.message_id === messageId;
      const live = index === fallback;
      if (!named && !live) return row;
      if (row.role !== "assistant") return row;
      return { ...row, status };
    });
    return { ...state, messages };
  }
  return state;
}

type WatchOptions = {
  url: string;
  signal: AbortSignal;
  onEvent: (event: ChatEvent) => void;
  socketFactory?: (url: string) => WebSocket;
  sleep?: (ms: number) => Promise<void>;
};

export async function watchChat(options: WatchOptions): Promise<void> {
  const sleep = options.sleep ?? ((ms: number) => new Promise((resolve) => setTimeout(resolve, ms)));
  const factory = options.socketFactory ?? ((url: string) => new WebSocket(url));
  let attempt = 0;
  while (!options.signal.aborted) {
    try {
      await new Promise<void>((resolve, reject) => {
        const socket = factory(options.url);
        let failed = false;
        const previousClose = socket.onclose;
        socket.onmessage = (message) => {
          const event = JSON.parse(String(message.data)) as ChatEvent;
          options.onEvent(event);
        };
        socket.onerror = () => {
          failed = true;
        };
        socket.onclose = (event) => {
          previousClose?.call(socket, event);
          if (failed) reject(new Error("socket failed"));
          else resolve();
        };
      });
      if (options.signal.aborted) return;
      attempt = 0;
      await sleep(backoffDelay(0));
    } catch {
      if (options.signal.aborted) return;
      await sleep(backoffDelay(attempt));
      attempt += 1;
    }
  }
}
