"use client";

import { Bot, FileBarChart, Loader2, RotateCcw, Send, ShieldCheck, User as UserIcon } from "lucide-react";
import Link from "next/link";
import { Fragment, useEffect, useRef, useState } from "react";
import { ErrorBox, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

interface Source {
  key: string;
  title: string;
  date_from: string;
  date_to: string;
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
  error?: boolean;
}

interface AnalystStatus {
  configured: boolean;
  model: string;
}

const STORAGE_KEY = "rms_analyst_chat";
const HISTORY_SENT = 12; // earlier messages sent along so follow-up questions keep their context

const SUGGESTIONS = [
  "How are sales today compared with the same day last week?",
  "What were my top 5 items this month, and which items didn't sell?",
  "Was I profitable last month? Break down the main costs.",
  "Which ingredients are low and need reordering?",
  "Which hours and weekdays are busiest?",
  "Did any cash shift this week close short?",
];

export default function AnalystPage() {
  const status = useApi<AnalystStatus>("/analyst/status");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  // keep the conversation while moving around the app (cleared when the browser tab closes)
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(STORAGE_KEY);
      if (saved) setMessages(JSON.parse(saved));
    } catch {
      /* ignore */
    }
  }, []);
  useEffect(() => {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(messages));
    } catch {
      /* ignore */
    }
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, busy]);

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const history = messages
      .filter((m) => !m.error)
      .slice(-HISTORY_SENT)
      .map((m) => ({ role: m.role, content: m.content }));
    setMessages((m) => [...m, { role: "user", content: q }]);
    setInput("");
    setBusy(true);
    try {
      const res = await api.post<{ answer: string; sources: Source[] }>("/analyst/ask", { question: q, history });
      setMessages((m) => [...m, { role: "assistant", content: res.answer || "(no answer)", sources: res.sources }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "assistant", content: (e as Error).message, error: true }]);
    } finally {
      setBusy(false);
    }
  }

  const configured = status.data?.configured;

  return (
    <div className="flex h-[calc(100vh-5rem)] flex-col lg:h-[calc(100vh-3rem)]">
      <PageHeader
        title="Ask AI"
        subtitle="Your AI Business Analyst answers questions from the app's reports. It can read, never change, your data."
        actions={
          messages.length > 0 && (
            <button className="btn-secondary" onClick={() => setMessages([])} disabled={busy}>
              <RotateCcw size={16} /> New chat
            </button>
          )
        }
      />
      <ErrorBox message={status.error} />
      {status.loading && !status.data && <Spinner />}

      {status.data && !configured && (
        <div className="card mb-4 border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <div className="font-semibold">The AI Business Analyst is switched off</div>
          <p className="mt-1">
            Add your AI provider&apos;s API key to the server&apos;s <code className="rounded bg-amber-100 px-1">.env</code> file as{" "}
            <code className="rounded bg-amber-100 px-1">OPENAI_API_KEY=...</code> and restart the backend. Optionally set{" "}
            <code className="rounded bg-amber-100 px-1">ANALYST_MODEL</code> (now {status.data.model}), and <code className="rounded bg-amber-100 px-1">OPENAI_BASE_URL</code> for a
            compatible provider such as DeepSeek.
          </p>
        </div>
      )}

      <div className="card flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          {messages.length === 0 && (
            <div className="mx-auto max-w-2xl py-6 text-center">
              <Bot className="mx-auto text-brand-600" size={36} />
              <h2 className="mt-2 text-lg font-semibold text-slate-900">What would you like to know about the business?</h2>
              <p className="mt-1 flex items-center justify-center gap-1 text-sm text-slate-500">
                <ShieldCheck size={15} /> Read-only: it looks at your reports and can&apos;t change orders, stock or settings.
              </p>
              <div className="mt-5 grid gap-2 sm:grid-cols-2">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    className="rounded-lg border border-slate-200 p-3 text-left text-sm text-slate-700 hover:border-brand-400 hover:bg-brand-50 disabled:opacity-50"
                    disabled={!configured || busy}
                    onClick={() => ask(s)}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m, i) => (
            <div key={i} className={m.role === "user" ? "flex justify-end gap-2" : "flex gap-2"}>
              {m.role === "assistant" && (
                <div className="mt-0.5 h-7 w-7 shrink-0 rounded-full bg-brand-100 p-1.5 text-brand-700">
                  <Bot size={16} />
                </div>
              )}
              <div
                className={
                  m.role === "user"
                    ? "max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-tr-sm bg-brand-600 px-4 py-2.5 text-sm text-white"
                    : m.error
                      ? "max-w-[85%] rounded-2xl rounded-tl-sm border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700"
                      : "min-w-0 max-w-[85%] rounded-2xl rounded-tl-sm bg-slate-100 px-4 py-2.5 text-sm text-slate-800"
                }
              >
                {m.role === "assistant" && !m.error ? <Markdown text={m.content} /> : m.content}
                {m.sources && m.sources.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5 border-t border-slate-200 pt-2">
                    {m.sources.map((s) => (
                      <SourceChip key={`${s.key}-${s.date_from}-${s.date_to}`} source={s} />
                    ))}
                  </div>
                )}
              </div>
              {m.role === "user" && (
                <div className="mt-0.5 h-7 w-7 shrink-0 rounded-full bg-slate-200 p-1.5 text-slate-600">
                  <UserIcon size={16} />
                </div>
              )}
            </div>
          ))}

          {busy && (
            <div className="flex items-center gap-2 text-sm text-slate-500">
              <Loader2 size={16} className="animate-spin" /> Reading your reports...
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form
          className="flex gap-2 border-t border-slate-200 p-3"
          onSubmit={(e) => {
            e.preventDefault();
            ask(input);
          }}
        >
          <textarea
            className="input min-h-[42px] flex-1 resize-none"
            rows={1}
            maxLength={2000}
            placeholder={configured ? "Ask about sales, items, costs, stock, staff, cash shifts..." : "Add an AI provider key to start"}
            value={input}
            disabled={!configured}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                ask(input);
              }
            }}
          />
          <button type="submit" className="btn-primary" disabled={!configured || busy || !input.trim()}>
            <Send size={16} /> Ask
          </button>
        </form>
      </div>
    </div>
  );
}

function SourceChip({ source }: { source: Source }) {
  const range = source.date_from === source.date_to ? source.date_from : `${source.date_from} to ${source.date_to}`;
  const label = (
    <>
      <FileBarChart size={12} /> {source.title} · {range}
    </>
  );
  const cls = "inline-flex items-center gap-1 rounded-full bg-white px-2 py-0.5 text-xs text-slate-600 ring-1 ring-slate-200";
  if (source.key === "dashboard") {
    return (
      <Link href="/" className={`${cls} hover:ring-brand-400`}>
        {label}
      </Link>
    );
  }
  return (
    <Link href={`/reports/${source.key}?date_from=${source.date_from}&date_to=${source.date_to}`} className={`${cls} hover:ring-brand-400`}>
      {label}
    </Link>
  );
}

// ------------------------------------------------------------------ tiny markdown (bold, lists, tables, headings)

function inline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={i} className="rounded bg-white px-1">{part.slice(1, -1)}</code>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

function cells(row: string): string[] {
  return row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*\|.*\|\s*$/.test(line)) {
      const rows: string[] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      const body = rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r));
      const [head, ...rest] = body;
      blocks.push(
        <div key={blocks.length} className="my-2 overflow-x-auto">
          <table className="min-w-full text-xs">
            <thead>
              <tr>{cells(head ?? "").map((c, j) => <th key={j} className="border-b border-slate-300 px-2 py-1 text-left font-semibold">{inline(c)}</th>)}</tr>
            </thead>
            <tbody>
              {rest.map((r, k) => (
                <tr key={k}>{cells(r).map((c, j) => <td key={j} className="border-b border-slate-200 px-2 py-1">{inline(c)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items: string[] = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s+/, ""));
      const Tag = ordered ? "ol" : "ul";
      blocks.push(
        <Tag key={blocks.length} className={`my-1 space-y-0.5 pl-5 ${ordered ? "list-decimal" : "list-disc"}`}>
          {items.map((it, k) => <li key={k}>{inline(it)}</li>)}
        </Tag>,
      );
      continue;
    }
    const heading = /^#{1,6}\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(<div key={blocks.length} className="mt-2 font-semibold">{inline(heading[1])}</div>);
    } else if (line.trim()) {
      blocks.push(<p key={blocks.length} className="my-1">{inline(line)}</p>);
    }
    i++;
  }
  return <div>{blocks}</div>;
}
