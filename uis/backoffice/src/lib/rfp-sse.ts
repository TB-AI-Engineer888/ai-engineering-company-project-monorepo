export const RFP_TICKET_CREATED = "rfp_ticket_created";

export type RfpTicketNotice = {
  id: string;
  ticket_id: string;
  rfp_id: string | null;
  client_name: string | null;
  client_country: string | null;
  program_type: string | null;
  status: string;
  created_at: string;
};

export type SseMessage = {
  id: string;
  event: string;
  data: string;
};

export function backoffDelay(attempt: number): number {
  return Math.min(30_000, 1_000 * 2 ** attempt);
}

export function addTicketOnce<T extends { ticket_id: string }>(
  tickets: T[],
  incoming: T,
): { tickets: T[]; added: boolean } {
  if (tickets.some((row) => row.ticket_id === incoming.ticket_id)) {
    return { tickets, added: false };
  }
  return { tickets: [incoming, ...tickets], added: true };
}

export function addNoticeOnce(notices: RfpTicketNotice[], incoming: RfpTicketNotice): RfpTicketNotice[] {
  if (notices.some((row) => row.ticket_id === incoming.ticket_id)) return notices;
  return [incoming, ...notices];
}

export function parseSseBuffer(buffer: string): { messages: SseMessage[]; rest: string } {
  const parts = buffer.split(/\r?\n\r?\n/);
  const rest = parts.pop() ?? "";
  const messages: SseMessage[] = [];
  for (const block of parts) {
    if (!block.trim()) continue;
    let id = "";
    let event = "";
    const dataLines: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("id:")) id = line.slice(3).trim();
      else if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (!event && dataLines.length === 0) continue;
    messages.push({ id, event, data: dataLines.join("\n") });
  }
  return { messages, rest };
}

export function noticeFromMessage(message: SseMessage): RfpTicketNotice | null {
  if (message.event !== RFP_TICKET_CREATED || !message.data) return null;
  const body = JSON.parse(message.data) as Partial<RfpTicketNotice>;
  if (!body.ticket_id || !body.status) return null;
  return {
    id: message.id,
    ticket_id: body.ticket_id,
    rfp_id: body.rfp_id ?? null,
    client_name: body.client_name ?? null,
    client_country: body.client_country ?? null,
    program_type: body.program_type ?? null,
    status: body.status,
    created_at: body.created_at ?? "",
  };
}

type ReadOptions = {
  token: string;
  signal: AbortSignal;
  lastEventId: string | null;
  onNotice: (notice: RfpTicketNotice) => void;
  onGap: () => void;
  fetchImpl?: typeof fetch;
};

export async function readRfpStream(options: ReadOptions): Promise<string | null> {
  const headers = new Headers({
    Authorization: `Bearer ${options.token}`,
    Accept: "text/event-stream",
  });
  if (options.lastEventId) headers.set("Last-Event-ID", options.lastEventId);
  const response = await (options.fetchImpl ?? fetch)("/api/rfp/tickets/stream", {
    headers,
    signal: options.signal,
  });
  if (response.status === 401) {
    const error = new Error("Not authenticated") as Error & { status?: number };
    error.status = 401;
    throw error;
  }
  if (!response.ok || !response.body) {
    throw new Error(`SSE failed (${response.status})`);
  }
  if (response.headers.get("X-SSE-Gap") === "true") options.onGap();

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let lastEventId = options.lastEventId;
  while (!options.signal.aborted) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSseBuffer(buffer);
    buffer = parsed.rest;
    for (const message of parsed.messages) {
      const notice = noticeFromMessage(message);
      if (!notice) continue;
      lastEventId = notice.id || lastEventId;
      options.onNotice(notice);
    }
  }
  return lastEventId;
}

type WatchOptions = {
  token: () => string | null;
  signal: AbortSignal;
  onNotice: (notice: RfpTicketNotice) => void;
  onGap: () => void;
  sleep?: (ms: number) => Promise<void>;
  fetchImpl?: typeof fetch;
};

function unauthorized(error: unknown): boolean {
  return typeof error === "object" && error !== null && "status" in error && error.status === 401;
}

export async function watchRfpTickets(options: WatchOptions): Promise<void> {
  const sleep = options.sleep ?? ((ms: number) => new Promise((resolve) => setTimeout(resolve, ms)));
  let attempt = 0;
  let lastEventId: string | null = null;
  while (!options.signal.aborted) {
    const token = options.token();
    if (!token) return;
    try {
      const nextId = await readRfpStream({
        token,
        signal: options.signal,
        lastEventId,
        onNotice: options.onNotice,
        onGap: options.onGap,
        fetchImpl: options.fetchImpl,
      });
      if (nextId) lastEventId = nextId;
      if (options.signal.aborted) return;
      attempt = 0;
      await sleep(backoffDelay(0));
    } catch (error) {
      if (options.signal.aborted || unauthorized(error)) return;
      await sleep(backoffDelay(attempt));
      attempt += 1;
    }
    if (options.signal.aborted) return;
  }
}
