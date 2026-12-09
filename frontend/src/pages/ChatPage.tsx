import { useState, type FormEvent } from "react";

import { ApiError, apiFetch } from "../api/client";
import type { ChatResponse } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { canOperate } from "../lib/format";

interface Message {
  role: "user" | "assistant";
  text: string;
  tools?: string[];
}

export function ChatPage() {
  const { authRequired, user } = useAuth();
  const [messages, setMessages] = useState<Message[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!canOperate(authRequired, user?.role)) {
    return (
      <section>
        <h1>AI Chat</h1>
        <p className="muted">The chat needs the operator role or higher.</p>
      </section>
    );
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!message || busy) return;
    setMessages((list) => [...list, { role: "user", text: message }]);
    setText("");
    setBusy(true);
    setError(null);
    try {
      const answer = await apiFetch<ChatResponse>("/api/v1/chat", {
        method: "POST",
        body: threadId ? { message, thread_id: threadId } : { message },
        timeoutMs: 180_000,
      });
      setThreadId(answer.thread_id);
      setMessages((list) => [...list, { role: "assistant", text: answer.reply, tools: answer.tools_used }]);
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError(caught.status === 0 ? "No answer: the server could not be reached, or the model took too long." : caught.message);
      } else {
        setError("The message could not be sent.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <div className="page-head">
        <h1>AI Chat</h1>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setMessages([]);
            setThreadId(null);
            setError(null);
          }}
        >
          New conversation
        </button>
      </div>
      <p className="muted small">The agent only reads (logs, pods, metrics). It can not change anything. A local model can take a minute to answer.</p>
      <div className="card block chat">
        {messages.length === 0 && <p className="muted">Ask for example: Why is demo-api restarting?</p>}
        {messages.map((message, index) => (
          <div key={index} className={`bubble ${message.role}`}>
            <div className="muted small">{message.role === "user" ? "You" : "OpsPilot"}</div>
            <div className="reply">{message.text}</div>
            {message.tools && message.tools.length > 0 && (
              <div className="small">
                Tools used:{" "}
                {message.tools.map((tool) => (
                  <span key={tool} className="badge">
                    {tool}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
        {busy && <p className="muted">Thinking...</p>}
      </div>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <form onSubmit={(e) => void send(e)}>
        <label>
          Message
          <textarea value={text} onChange={(e) => setText(e.target.value)} maxLength={4000} rows={3} />
        </label>
        <button type="submit" disabled={busy || text.trim() === ""}>
          Send
        </button>
      </form>
    </section>
  );
}