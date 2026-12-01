import {
  addNoticeOnce,
  addTicketOnce,
  backoffDelay,
  parseSseBuffer,
  watchRfpTickets,
  type RfpTicketNotice,
} from "../src/lib/rfp-sse";

const notice = (ticketId: string, id = "1"): RfpTicketNotice => ({
  id,
  ticket_id: ticketId,
  rfp_id: "HCR-ABCDEF12",
  client_name: "Meridian Manufacturing, Inc.",
  client_country: "US",
  program_type: "occupational health",
  status: "analyzing",
  created_at: "2026-07-24T14:32:00Z",
});

function streamOf(text: string): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(text));
      controller.close();
    },
  });
}

function frame(id: string, ticketId: string): string {
  const data = JSON.stringify({
    ticket_id: ticketId,
    rfp_id: "HCR-ABCDEF12",
    client_name: "Meridian Manufacturing, Inc.",
    client_country: "US",
    program_type: "occupational health",
    status: "analyzing",
    created_at: "2026-07-24T14:32:00Z",
  });
  return `id: ${id}\nevent: rfp_ticket_created\ndata: ${data}\n\n`;
}

test("backoff grows and then stops at 30 seconds", () => {
  expect(backoffDelay(0)).toBe(1000);
  expect(backoffDelay(1)).toBe(2000);
  expect(backoffDelay(2)).toBe(4000);
  expect(backoffDelay(5)).toBe(30000);
  expect(backoffDelay(8)).toBe(30000);
});

test("the same ticket_id is not added twice", () => {
  const first = addTicketOnce([{ ticket_id: "already" }], { ticket_id: "tkt-1" });
  const second = addTicketOnce(first.tickets, { ticket_id: "tkt-1" });
  expect(first.added).toBe(true);
  expect(second.added).toBe(false);
  expect(second.tickets.map((row) => row.ticket_id)).toEqual(["tkt-1", "already"]);
  expect(addNoticeOnce([notice("tkt-1")], notice("tkt-1", "2"))).toHaveLength(1);
});

test("a split SSE buffer keeps the named event and ignores keep-alive", () => {
  const first = parseSseBuffer("id: 4\nevent: rfp_ticket_created\ndata: {");
  const second = parseSseBuffer(`${first.rest}"ticket_id":"tkt-9","status":"analyzing"}\n\n: keep-alive\n\n`);
  expect(second.messages).toHaveLength(1);
  expect(second.messages[0].event).toBe("rfp_ticket_created");
  expect(JSON.parse(second.messages[0].data).ticket_id).toBe("tkt-9");
});

test("a dropped connection waits with backoff and resumes from Last-Event-ID", async () => {
  const delays: number[] = [];
  const seen: string[] = [];
  const controller = new AbortController();
  let calls = 0;
  await watchRfpTickets({
    token: () => "session-token",
    signal: controller.signal,
    onNotice: (item) => seen.push(item.ticket_id),
    onGap: () => undefined,
    sleep: async (ms) => {
      delays.push(ms);
    },
    fetchImpl: async (_url, init) => {
      calls += 1;
      const headers = init?.headers as Headers;
      expect(headers.get("Authorization")).toBe("Bearer session-token");
      expect(String(_url)).toBe("/api/rfp/tickets/stream");
      if (calls === 1) throw new Error("network down");
      if (calls === 2) {
        expect(headers.get("Last-Event-ID")).toBeNull();
        return new Response(streamOf(`${frame("1", "tkt-1")}: keep-alive\n\n`), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      expect(headers.get("Last-Event-ID")).toBe("1");
      controller.abort();
      throw new DOMException("aborted", "AbortError");
    },
  });
  expect(delays).toEqual([1000, 1000]);
  expect(seen).toEqual(["tkt-1"]);
});

test("repeated drops increase the backoff", async () => {
  const delays: number[] = [];
  const controller = new AbortController();
  await watchRfpTickets({
    token: () => "session-token",
    signal: controller.signal,
    onNotice: () => undefined,
    onGap: () => undefined,
    sleep: async (ms) => {
      delays.push(ms);
      if (delays.length === 3) controller.abort();
    },
    fetchImpl: async () => {
      throw new Error("network down");
    },
  });
  expect(delays).toEqual([1000, 2000, 4000]);
});
