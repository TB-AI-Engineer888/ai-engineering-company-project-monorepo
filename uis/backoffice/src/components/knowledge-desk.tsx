"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  CHAT_SESSION_KEY,
  applyChatEvent,
  chatSocketUrl,
  watchChat,
  type ChatMessage,
  type ChatState,
} from "@/lib/chat-ws";
import { getToken } from "@/lib/session";

const EXAMPLES = [
  "Which regime applies to a UK clinic reminder, HIPAA or UK GDPR?",
  "When does a no-show fee differ between the United States and the United Kingdom?",
  "What may staff ask the compliance assistant about appointment policy?",
];

function rememberSession(): string {
  const saved = window.sessionStorage.getItem(CHAT_SESSION_KEY);
  if (saved) return saved;
  const created = `chat_${crypto.randomUUID().replace(/-/g, "").slice(0, 8)}`;
  window.sessionStorage.setItem(CHAT_SESSION_KEY, created);
  return created;
}

export function KnowledgeDesk() {
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState("");
  const stateRef = useRef<ChatState>({ messages: [], lastSequence: 0 });
  const socketRef = useRef<WebSocket | null>(null);

  const streaming = messages.some((row) => row.status === "streaming");

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setError("Sign in before opening the compliance assistant.");
      return;
    }
    const id = rememberSession();
    setSessionId(id);
    const origin = process.env.NEXT_PUBLIC_API_ORIGIN || "http://127.0.0.1:43180";
    const url = chatSocketUrl(origin, token, id);
    const controller = new AbortController();
    setConnected(true);
    void watchChat({
      url,
      signal: controller.signal,
      socketFactory: (nextUrl) => {
        const socket = new WebSocket(nextUrl);
        socketRef.current = socket;
        socket.onopen = () => setConnected(true);
        socket.onclose = () => setConnected(false);
        return socket;
      },
      onEvent: (event) => {
        const next = applyChatEvent(stateRef.current, event);
        stateRef.current = next;
        setMessages(next.messages);
        setError(null);
      },
    }).catch(() => {
      setError("The compliance assistant connection failed.");
    });
    return () => {
      controller.abort();
      socketRef.current?.close();
    };
  }, []);

  function send(text: string) {
    const socket = socketRef.current;
    const trimmed = text.trim();
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setError("The assistant is reconnecting. Try again in a moment.");
      return;
    }
    if (streaming) {
      socket.send(
        JSON.stringify({
          event: "interrupt_requested",
          data: { session_id: sessionId, new_input: trimmed },
        }),
      );
    } else {
      socket.send(
        JSON.stringify({
          event: "user_message",
          data: { session_id: sessionId, text: trimmed },
        }),
      );
    }
    setQuestion("");
  }

  function stop() {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    socket.send(
      JSON.stringify({
        event: "interrupt_requested",
        data: { session_id: sessionId, new_input: "" },
      }),
    );
  }

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">Compliance assistant</h2>
        <p className="mt-2 text-muted-foreground">
          Staff questions about HIPAA and UK GDPR stream here as they are written. Send another question to stop the reply and start a new one.
        </p>
      </div>

      {error ? (
        <Alert variant="destructive">
          <AlertTitle>The assistant is not connected</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Conversation</CardTitle>
          <CardDescription>
            {connected ? "Connected" : "Reconnecting"} · session {sessionId || "pending"}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {messages.length === 0 ? (
            <p className="text-sm text-muted-foreground">No messages yet. Ask a compliance question to start.</p>
          ) : (
            messages.map((message) => (
              <div
                key={message.message_id}
                className={
                  message.role === "user"
                    ? "rounded-lg border border-border bg-muted/40 px-3 py-2"
                    : "rounded-lg border border-border px-3 py-2"
                }
              >
                <div className="mb-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span>{message.role === "user" ? "Staff" : "Compliance assistant"}</span>
                  {message.status === "interrupted" ? <span>Interrupted</span> : null}
                  {message.status === "streaming" ? <span>Writing</span> : null}
                </div>
                <p className="whitespace-pre-wrap text-sm leading-6">{message.text || (message.status === "streaming" ? "…" : "")}</p>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Ask</CardTitle>
          <CardDescription>The reply appears token by token. Stop leaves the partial reply on screen.</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="flex flex-col gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!question.trim()) return;
              send(question);
            }}
          >
            <div className="grid gap-1.5">
              <Label htmlFor="desk-question">Question for the compliance assistant</Label>
              <textarea
                id="desk-question"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                rows={3}
                className="w-full rounded-lg border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
              />
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              {EXAMPLES.map((example) => (
                <Button key={example} type="button" variant="outline" onClick={() => setQuestion(example)}>
                  {example}
                </Button>
              ))}
            </div>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Button type="submit" disabled={!question.trim()}>
                {streaming ? "Send and stop the current reply" : "Send"}
              </Button>
              <Button type="button" variant="outline" disabled={!streaming} onClick={stop}>
                Stop reply
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
