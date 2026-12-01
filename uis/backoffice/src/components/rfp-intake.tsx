"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { LoaderCircle, Upload } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { apiRequest } from "@/lib/http";
import { addNoticeOnce, addTicketOnce, watchRfpTickets, type RfpTicketNotice } from "@/lib/rfp-sse";
import { getToken } from "@/lib/session";
import { cn } from "@/lib/utils";

type Check = { pass: boolean; details?: string; score?: number | null; missing_aspects?: string[]; rule_ids?: string[]; violations?: string[] };

type Evaluation = {
  overall_pass: boolean;
  feedback_for_generator: string;
  readability: Check;
  relevance: Check;
  compliance: Check;
  iteration?: number;
};

type Section = {
  department_id: string;
  contact_name: string;
  contact_role: string;
  key_aspects: string[];
  open_questions: string[];
  contains_phi: boolean;
  draft_content?: string | null;
  evaluation?: Evaluation | null;
  needs_human_review?: boolean;
  approval_status?: string | null;
  approver?: string | null;
  approved_at?: string | null;
};

type Metadata = {
  client_name: string | null;
  client_country: string | null;
  program_type: string | null;
  covered_population: string | null;
  deadline: string | null;
  budget_range: string | null;
  currency: string | null;
  estimated_tokens: number;
  processing_cost_band: string | null;
  classification_reason: string | null;
  contains_phi: boolean;
};

type Ticket = {
  ticket_id: string;
  rfp_id: string | null;
  status:
    | "analyzing"
    | "discarded"
    | "intake_complete"
    | "drafting"
    | "under_evaluation"
    | "needs_human_review"
    | "waiting_for_approval"
    | "done";
  original_filename: string;
  error_message: string | null;
  handoff_ready: boolean;
  handoff: {
    sales_summary?: string;
    ready_for_part_2?: boolean;
    ready_for_part_3?: boolean;
    part_2?: { evaluation_outcome?: string; needs_human_review?: string[] };
  } | null;
  created_at: string;
  metadata: Metadata | null;
  sections: Section[];
  final_document?: {
    ticket_id?: string;
    currency: string | null;
    body: string;
    generated_at: string;
    sections?: Record<string, { draft?: string; approver?: string; approved?: boolean }>;
  } | null;
  traces?: { department_id: string | null; agent: string; input: string; output: string; timestamp: string }[];
};

function statusLabel(ticket: Ticket): string {
  if (ticket.status === "under_evaluation" && ticket.handoff?.part_2?.evaluation_outcome === "passed") {
    return "Evaluation passed";
  }
  return {
    analyzing: "Analysing",
    discarded: "Discarded",
    intake_complete: "Intake complete",
    drafting: "Drafting",
    under_evaluation: "Evaluating",
    needs_human_review: "Needs human review",
    waiting_for_approval: "Waiting for approval",
    done: "Done",
  }[ticket.status];
}

function statusVariant(ticket: Ticket): "default" | "secondary" | "destructive" {
  if (ticket.status === "discarded" || ticket.status === "needs_human_review") return "destructive";
  if (ticket.status === "waiting_for_approval") return "secondary";
  if (ticket.status === "analyzing" || ticket.status === "drafting" || ticket.status === "under_evaluation") {
    if (ticket.handoff?.part_2?.evaluation_outcome === "passed") return "default";
    return "secondary";
  }
  return "default";
}

function inProgress(ticket: Ticket): boolean {
  if (ticket.status === "analyzing" || ticket.status === "drafting") return true;
  return ticket.status === "under_evaluation" && !ticket.handoff?.part_2;
}

export function RfpIntake() {
  const inputRef = useRef<HTMLInputElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [draftingId, setDraftingId] = useState<string | null>(null);
  const [decidingId, setDecidingId] = useState<string | null>(null);
  const [arrivals, setArrivals] = useState<RfpTicketNotice[]>([]);

  const refresh = useCallback(async () => {
    const payload = await apiRequest<{ tickets: Ticket[] }>("/api/rfp/tickets", {}, { session: true });
    setTickets(payload.tickets);
    setSelectedId((current) => current ?? payload.tickets[0]?.ticket_id ?? null);
  }, []);

  useEffect(() => {
    let cancelled = false;
    refresh()
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught.message : "Could not load tickets.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refresh]);

  useEffect(() => {
    const controller = new AbortController();
    void watchRfpTickets({
      token: getToken,
      signal: controller.signal,
      onNotice: (notice) => {
        setTickets((current) => {
          const next = addTicketOnce(current, ticketFromNotice(notice));
          if (!next.added) return current;
          setArrivals((rows) => addNoticeOnce(rows, notice));
          setSelectedId((currentId) => currentId ?? notice.ticket_id);
          return next.tickets;
        });
      },
      onGap: () => {
        refresh().catch((caught: unknown) => {
          setError(caught instanceof Error ? caught.message : "Could not recover missed tickets.");
        });
      },
    });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    if (!tickets.some(inProgress)) return;
    const timer = window.setInterval(() => {
      refresh().catch((caught: unknown) => {
        setError(caught instanceof Error ? caught.message : "Could not refresh tickets.");
      });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [tickets, refresh]);

  async function upload(file: File) {
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setError("Upload a PDF.");
      return;
    }
    setError(null);
    setUploading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      const created = await apiRequest<{ ticket_id: string; status: string }>(
        "/api/rfp/tickets",
        { method: "POST", body },
        { session: true },
      );
      setSelectedId(created.ticket_id);
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function generate(ticketId: string) {
    setError(null);
    setDraftingId(ticketId);
    try {
      await apiRequest(`/api/rfp/tickets/${ticketId}/response`, { method: "POST" }, { session: true });
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The draft could not be started.");
    } finally {
      setDraftingId(null);
    }
  }

  async function openApproval(ticketId: string) {
    setError(null);
    setDecidingId(ticketId);
    try {
      await apiRequest(`/api/rfp/tickets/${ticketId}/approval`, { method: "POST" }, { session: true });
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Approval could not start.");
    } finally {
      setDecidingId(null);
    }
  }

  async function decide(ticketId: string, departmentId: string, decision: string, note: string) {
    setError(null);
    setDecidingId(`${ticketId}:${departmentId}`);
    try {
      await apiRequest(
        `/api/rfp/tickets/${ticketId}/approval/${departmentId}`,
        { method: "POST", body: JSON.stringify({ decision, note }) },
        { session: true },
      );
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The decision could not be saved.");
    } finally {
      setDecidingId(null);
    }
  }

  const selected = tickets.find((ticket) => ticket.ticket_id === selectedId) ?? null;

  useEffect(() => {
    if (!selectedId || !detailRef.current) return;
    detailRef.current.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">RFP intake</h2>
        <p className="mt-2 max-w-2xl text-muted-foreground">
          Upload a client PDF. When intake is complete, generate each department’s proposal section from that handoff. The PDF is not read again.
        </p>
      </div>

      <div
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          if (!uploading) setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragOver(false);
          const file = event.dataTransfer.files[0];
          if (file) void upload(file);
        }}
        className={cn(
          "flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed px-6 py-10 text-center",
          dragOver ? "border-primary bg-accent" : "border-border bg-muted/40",
          uploading && "pointer-events-none opacity-60",
        )}
      >
        <Upload className="mb-3 size-8 text-muted-foreground" />
        <p className="font-medium">Drop an RFP PDF here</p>
        <p className="mt-1 text-sm text-muted-foreground">One ticket is created for each file.</p>
        <input
          ref={inputRef}
          type="file"
          accept="application/pdf,.pdf"
          className="hidden"
          disabled={uploading}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void upload(file);
          }}
        />
      </div>

      {uploading && (
        <div className="flex items-center gap-2 rounded-xl border border-border bg-card px-4 py-3 text-sm">
          <LoaderCircle className="size-4 animate-spin" />
          Accepting the PDF…
        </div>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertTitle>RFP intake could not continue</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {arrivals.length > 0 && (
        <Alert className="border-primary bg-accent">
          <AlertTitle>New RFP ticket</AlertTitle>
          <AlertDescription>
            <ul className="mt-1 space-y-1">
              {arrivals.map((notice) => (
                <li key={notice.ticket_id}>
                  {notice.client_name ?? notice.rfp_id} · {notice.client_country} · {notice.program_type} · Analysing
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}

      {loading ? (
        <p className="text-sm text-muted-foreground">Loading tickets…</p>
      ) : tickets.length === 0 ? (
        <Card>
          <CardHeader>
            <CardTitle>No RFPs yet</CardTitle>
            <CardDescription>Upload a PDF to open the first ticket.</CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <div className="space-y-2">
            {tickets.map((ticket) => (
              <button
                key={ticket.ticket_id}
                type="button"
                onClick={() => setSelectedId(ticket.ticket_id)}
                className={cn(
                  "w-full rounded-xl border px-4 py-3 text-left",
                  ticket.ticket_id === selectedId ? "border-primary bg-accent" : "border-border bg-card",
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="line-clamp-2 text-left text-sm font-medium" title={ticket.original_filename}>
                    {ticket.original_filename}
                  </p>
                  <span className="flex shrink-0 items-center gap-1">
                    {arrivals.some((notice) => notice.ticket_id === ticket.ticket_id) && (
                      <Badge>New</Badge>
                    )}
                    <Badge variant={statusVariant(ticket)}>{statusLabel(ticket)}</Badge>
                  </span>
                </div>
                <p className="mt-1 font-mono text-xs text-muted-foreground" title={ticket.ticket_id}>
                  {ticket.rfp_id ?? "Not an RFP"}
                </p>
              </button>
            ))}
          </div>
          {selected && (
            <div ref={detailRef}>
              <TicketDetail
                ticket={selected}
                drafting={draftingId === selected.ticket_id}
                deciding={decidingId !== null}
                onGenerate={() => generate(selected.ticket_id)}
                onOpenApproval={() => openApproval(selected.ticket_id)}
                onDecide={(departmentId, decision, note) => decide(selected.ticket_id, departmentId, decision, note)}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ticketFromNotice(notice: RfpTicketNotice): Ticket {
  return {
    ticket_id: notice.ticket_id,
    rfp_id: notice.rfp_id,
    status: "analyzing",
    original_filename: notice.client_name ?? "RFP",
    error_message: null,
    handoff_ready: false,
    handoff: null,
    created_at: notice.created_at,
    metadata: {
      client_name: notice.client_name,
      client_country: notice.client_country,
      program_type: notice.program_type,
      covered_population: null,
      deadline: null,
      budget_range: null,
      currency: null,
      estimated_tokens: 0,
      processing_cost_band: null,
      classification_reason: null,
      contains_phi: false,
    },
    sections: [],
    final_document: null,
    traces: [],
  };
}

function TicketDetail({
  ticket,
  drafting,
  deciding,
  onGenerate,
  onOpenApproval,
  onDecide,
}: {
  ticket: Ticket;
  drafting: boolean;
  deciding: boolean;
  onGenerate: () => void;
  onOpenApproval: () => void;
  onDecide: (departmentId: string, decision: string, note: string) => void;
}) {
  const meta = ticket.metadata;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            {meta?.client_name ?? ticket.original_filename}
            <Badge variant={statusVariant(ticket)}>{statusLabel(ticket)}</Badge>
          </CardTitle>
          <CardDescription>{meta?.classification_reason ?? "The PDF is in the intake queue."}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          {ticket.status === "intake_complete" && ticket.handoff_ready && (
            <Button type="button" onClick={onGenerate} disabled={drafting}>
              {drafting ? "Starting draft" : "Generate proposal draft"}
            </Button>
          )}
          {(ticket.status === "under_evaluation" || ticket.status === "needs_human_review") && ticket.handoff?.part_2 && (
            <Button type="button" onClick={onOpenApproval} disabled={deciding}>
              {deciding ? "Opening approval" : "Send for department approval"}
            </Button>
          )}
          {(ticket.status === "drafting" || (ticket.status === "under_evaluation" && !ticket.handoff?.part_2)) && (
            <p className="flex items-center gap-2 text-muted-foreground">
              <LoaderCircle className="size-4 animate-spin" />
              {ticket.status === "drafting" ? "Department sections are being drafted." : "The sections are being evaluated."}
            </p>
          )}
          {ticket.status === "needs_human_review" && (
            <Alert>
              <AlertTitle>Provisional draft</AlertTitle>
              <AlertDescription>
                At least one section is still failing after the iteration limit. The last draft stays on the ticket for review.
              </AlertDescription>
            </Alert>
          )}
          {ticket.status === "analyzing" && (
            <p className="flex items-center gap-2 text-muted-foreground">
              <LoaderCircle className="size-4 animate-spin" />
              {ticket.error_message ?? "Conversion and department review are still running."}
            </p>
          )}
          {meta && (
            <dl className="grid gap-3 sm:grid-cols-2">
              <Fact label="Country" value={meta.client_country} />
              <Fact label="Program" value={meta.program_type} />
              <Fact label="Covered population" value={meta.covered_population ?? "Not stated"} />
              <Fact label="Deadline" value={meta.deadline ?? "Not stated"} />
              <Fact label="Budget" value={meta.budget_range ?? "Not stated"} />
              <Fact label="Currency" value={meta.currency ?? "Not stated"} />
              <Fact
                label="Estimated processing cost"
                value={
                  meta.processing_cost_band
                    ? `${meta.processing_cost_band} (about ${meta.estimated_tokens} tokens)`
                    : null
                }
              />
            </dl>
          )}
          {meta?.contains_phi && (
            <Alert>
              <AlertTitle>Compliance flag</AlertTitle>
              <AlertDescription>
                Patient identifiers were removed and flagged for Claire Whitfield. They are not shown here.
              </AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {ticket.handoff?.sales_summary && (
        <Card>
          <CardHeader>
            <CardTitle>Who to ask</CardTitle>
            <CardDescription>
              {ticket.handoff.ready_for_part_2
                ? "Part 2 can start from this handoff. The PDF does not need to be parsed again."
                : "Intake summary"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="whitespace-pre-wrap font-sans text-sm leading-6">{ticket.handoff.sales_summary}</pre>
          </CardContent>
        </Card>
      )}

      {ticket.final_document && (
        <Card>
          <CardHeader>
            <CardTitle>Final proposal</CardTitle>
            <CardDescription>
              {ticket.final_document.currency ? `Quoted in ${ticket.final_document.currency}. ` : ""}
              Stored {new Date(ticket.final_document.generated_at).toLocaleString()}.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="whitespace-pre-wrap font-sans text-sm leading-6">{ticket.final_document.body}</pre>
          </CardContent>
        </Card>
      )}

      {ticket.sections.map((section) => (
        <Card key={section.department_id}>
          <CardHeader>
            <CardTitle>{section.contact_name}</CardTitle>
            <CardDescription>{section.contact_role}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            {section.needs_human_review && <Badge variant="destructive">Provisional</Badge>}
            {section.approval_status === "approved" && <Badge>Approved by {section.approver}</Badge>}
            {section.approval_status === "interrupted" && <Badge variant="secondary">Waiting for {section.contact_name}</Badge>}
            {resolutionNote(ticket, section.department_id) && (
              <p className="text-muted-foreground">{resolutionNote(ticket, section.department_id)}</p>
            )}
            {section.approval_status === "iteration_limit" && <Badge variant="destructive">Iteration limit</Badge>}
            {ticket.status === "waiting_for_approval" && section.approval_status === "interrupted" && (
              <ApprovalActions
                disabled={deciding}
                onDecide={(decision, note) => onDecide(section.department_id, decision, note)}
              />
            )}
            {section.evaluation && (
              <p>
                {section.evaluation.overall_pass ? "Evaluation passed." : "Evaluation failed."}{" "}
                {section.evaluation.feedback_for_generator}
              </p>
            )}
            {section.draft_content && <p className="whitespace-pre-wrap leading-6">{section.draft_content}</p>}
            {section.key_aspects.map((aspect) => (
              <p key={aspect}>{aspect}</p>
            ))}
            {section.open_questions.map((question) => (
              <p key={question} className="text-muted-foreground">
                Open question: {question}
              </p>
            ))}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function resolutionNote(ticket: Ticket, departmentId: string) {
  const traces = (ticket.traces || []).filter((item) => item.department_id === departmentId);
  const latest = traces[traces.length - 1];
  if (!latest) return "";
  if (!/phi-detected|baa-dpa-mismatch|capacity-vs-population/.test(latest.output)) return "";
  return latest.output;
}

function ApprovalActions({
  disabled,
  onDecide,
}: {
  disabled: boolean;
  onDecide: (decision: string, note: string) => void;
}) {
  const [note, setNote] = useState("");
  return (
    <div className="space-y-2">
      <Input value={note} onChange={(event) => setNote(event.target.value)} placeholder="Note for this department" />
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={disabled} onClick={() => onDecide("approve", note)}>
          Approve
        </Button>
        <Button type="button" variant="secondary" disabled={disabled} onClick={() => onDecide("request_changes", note)}>
          Request changes
        </Button>
        <Button type="button" variant="destructive" disabled={disabled} onClick={() => onDecide("reject", note)}>
          Reject
        </Button>
      </div>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string | null }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="mt-1">{value ?? "Not stated"}</dd>
    </div>
  );
}
