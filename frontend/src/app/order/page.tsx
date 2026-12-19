"use client";

import { Loader2, RotateCcw, Send, ShoppingBag, UtensilsCrossed } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Public ordering chat (no staff login). Talks only to /api/public/order/*: the AI assistant builds the
 * order and staff accept it on the Online Orders screen. The chat token lives in this browser tab only.
 */

interface Status {
  open: boolean;
  restaurant_name: string;
  order_types: string[];
  opening_hours: string;
  phone: string;
  currency: string;
}

interface Cart {
  lines: { name: string; quantity: number; options: string[]; notes: string; line_total: number }[];
  subtotal: number;
  tax: number;
  delivery_fee: number;
  total: number;
  order_type: string | null;
}

interface PlacedOrder {
  ref: string;
  status: "pending" | "accepted" | "rejected";
  reject_reason: string;
  total: number;
  order_type: string;
}

interface Msg {
  role: "customer" | "assistant";
  text: string;
}

const TOKEN_KEY = "rms_order_chat";
const MSGS_KEY = "rms_order_msgs";

async function call<T>(method: string, path: string, body?: unknown, token?: string | null): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers["X-Chat-Token"] = token;
  const res = await fetch(`/api/public/order${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data && typeof (data as { detail: unknown }).detail === "string"
      ? (data as { detail: string }).detail
      : "Something went wrong. Please try again.";
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return data as T;
}

function amount(currency: string, v: number) {
  const s = v.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  return `${currency} ${s}`;
}

export default function OrderChatPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<PlacedOrder | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    document.title = "Order online";
    call<Status>("GET", "/status").then(setStatus).catch(() => setStatus(null));
    try {
      setToken(sessionStorage.getItem(TOKEN_KEY));
      setMsgs(JSON.parse(sessionStorage.getItem(MSGS_KEY) || "[]"));
    } catch {
      /* storage unavailable */
    }
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(MSGS_KEY, JSON.stringify(msgs.slice(-60)));
    } catch {
      /* ignore */
    }
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs]);

  // after the order is placed, check every 15 s whether the restaurant accepted it
  const poll = useCallback(async () => {
    if (!token) return;
    try {
      const r = await call<{ order: PlacedOrder | null }>("GET", "/chat/order", undefined, token);
      if (r.order) setOrder(r.order);
    } catch {
      /* chat ended */
    }
  }, [token]);
  useEffect(() => {
    if (!order || order.status !== "pending") return;
    const t = setInterval(poll, 15000);
    return () => clearInterval(t);
  }, [order, poll]);
  useEffect(() => {
    if (token) poll();
  }, [token, poll]);

  const newChat = () => {
    try {
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(MSGS_KEY);
    } catch {
      /* ignore */
    }
    setToken(null);
    setMsgs([]);
    setCart(null);
    setOrder(null);
    setError(null);
  };

  const ensureToken = async (): Promise<string> => {
    if (token) return token;
    const r = await call<{ token: string }>("POST", "/chat", {});
    try {
      sessionStorage.setItem(TOKEN_KEY, r.token);
    } catch {
      /* ignore */
    }
    setToken(r.token);
    return r.token;
  };

  const send = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    setInput("");
    setMsgs((m) => [...m, { role: "customer", text }]);
    try {
      let tok = await ensureToken();
      let r;
      try {
        r = await call<{ reply: string; cart: Cart | null; order: PlacedOrder | null }>("POST", "/chat/message", { message: text }, tok);
      } catch (err) {
        if ((err as { status?: number }).status !== 410 || order) throw err;
        // the old chat ended (idle too long): start a fresh one and send again
        setToken(null);
        try {
          sessionStorage.removeItem(TOKEN_KEY);
        } catch {
          /* ignore */
        }
        const fresh = await call<{ token: string }>("POST", "/chat", {});
        tok = fresh.token;
        try {
          sessionStorage.setItem(TOKEN_KEY, tok);
        } catch {
          /* ignore */
        }
        setToken(tok);
        r = await call<{ reply: string; cart: Cart | null; order: PlacedOrder | null }>("POST", "/chat/message", { message: text }, tok);
      }
      setMsgs((m) => [...m, { role: "assistant", text: r.reply }]);
      setCart(r.cart);
      if (r.order) setOrder(r.order);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const cur = status?.currency || "Rs";

  if (status && !status.open) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
        <div className="card max-w-md p-8 text-center">
          <UtensilsCrossed className="mx-auto mb-3 text-brand-600" size={36} />
          <h1 className="text-xl font-bold">{status.restaurant_name}</h1>
          <p className="mt-2 text-slate-600">Online ordering is closed right now.</p>
          {status.opening_hours && <p className="mt-1 text-sm text-slate-500">Opening hours: {status.opening_hours}</p>}
          {status.phone && <p className="mt-1 text-sm text-slate-500">Call us: {status.phone}</p>}
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-slate-50">
      <header className="flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-3">
        <div className="rounded-lg bg-brand-600 p-2 text-white">
          <UtensilsCrossed size={18} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate font-bold">{status?.restaurant_name ?? "Order online"}</div>
          <div className="truncate text-xs text-slate-500">
            {status?.order_types.length ? status.order_types.map((t) => (t === "delivery" ? "Delivery" : "Takeaway")).join(" · ") : "Order online"}
            {status?.opening_hours ? ` · ${status.opening_hours}` : ""}
          </div>
        </div>
        {(msgs.length > 0 || order) && (
          <button className="btn-secondary text-sm" onClick={newChat}>
            <RotateCcw size={14} /> New chat
          </button>
        )}
      </header>

      <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-4 p-4 lg:flex-row">
        <section className="card flex min-h-[60vh] flex-1 flex-col">
          <div className="flex-1 space-y-3 overflow-y-auto p-4">
            {msgs.length === 0 && (
              <div className="rounded-lg bg-brand-50 p-4 text-sm text-slate-700">
                Assalam o alaikum! Tell me what you&apos;d like to order, or ask about the menu, prices or our hours. English or Roman Urdu are both fine.
                <div className="mt-1 text-xs text-slate-500">Example: &quot;2 chicken karahi half aur 4 naan, takeaway&quot;</div>
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={i} className={m.role === "customer" ? "flex justify-end" : "flex justify-start"}>
                <div
                  className={
                    m.role === "customer"
                      ? "max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-brand-600 px-4 py-2 text-sm text-white"
                      : "max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2 text-sm text-slate-800"
                  }
                >
                  {m.text}
                </div>
              </div>
            ))}
            {busy && (
              <div className="flex items-center gap-2 text-sm text-slate-500">
                <Loader2 size={14} className="animate-spin" /> Typing...
              </div>
            )}
            <div ref={bottom} />
          </div>
          {error && <div className="mx-4 mb-2 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</div>}
          <form onSubmit={send} className="flex gap-2 border-t border-slate-200 p-3">
            <input
              className="input flex-1"
              placeholder={order ? "Order sent. Start a new chat to order again." : "Type your message..."}
              value={input}
              maxLength={500}
              disabled={busy || !!order}
              onChange={(e) => setInput(e.target.value)}
              autoFocus
            />
            <button className="btn-primary" disabled={busy || !input.trim()} aria-label="Send">
              <Send size={16} />
            </button>
          </form>
        </section>

        <aside className="w-full space-y-4 lg:w-80">
          {order && (
            <div
              className={
                order.status === "accepted"
                  ? "card border-emerald-300 bg-emerald-50 p-4"
                  : order.status === "rejected"
                    ? "card border-red-300 bg-red-50 p-4"
                    : "card border-amber-300 bg-amber-50 p-4"
              }
            >
              <div className="text-xs uppercase tracking-wide text-slate-500">Your order</div>
              <div className="text-lg font-bold">{order.ref}</div>
              <div className="text-sm">
                {order.status === "pending" && "Sent. Waiting for the restaurant to confirm..."}
                {order.status === "accepted" && "Confirmed! Your food is being prepared."}
                {order.status === "rejected" && `Sorry, the restaurant couldn't accept it. ${order.reject_reason}`}
              </div>
              <div className="mt-1 text-sm font-medium">Total {amount(cur, order.total)}</div>
            </div>
          )}
          {cart && !order && cart.lines.length > 0 && (
            <div className="card p-4">
              <div className="mb-2 flex items-center gap-2 font-semibold">
                <ShoppingBag size={16} /> Your cart
              </div>
              <ul className="space-y-1 text-sm">
                {cart.lines.map((l, i) => (
                  <li key={i} className="flex justify-between gap-2">
                    <span>
                      {l.quantity} × {l.name}
                      {l.options.length > 0 && <span className="text-slate-500"> ({l.options.join(", ")})</span>}
                    </span>
                    <span className="whitespace-nowrap">{amount(cur, l.line_total)}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-2 space-y-0.5 border-t border-slate-200 pt-2 text-sm">
                <div className="flex justify-between text-slate-500"><span>Subtotal</span><span>{amount(cur, cart.subtotal)}</span></div>
                {cart.tax > 0 && <div className="flex justify-between text-slate-500"><span>Tax</span><span>{amount(cur, cart.tax)}</span></div>}
                {cart.delivery_fee > 0 && <div className="flex justify-between text-slate-500"><span>Delivery fee</span><span>{amount(cur, cart.delivery_fee)}</span></div>}
                <div className="flex justify-between font-semibold"><span>Total</span><span>{amount(cur, cart.total)}</span></div>
              </div>
            </div>
          )}
          <p className="text-xs text-slate-400">
            Prices and totals come from the restaurant&apos;s system. Your order is confirmed only when the restaurant accepts it. Payment is
            made on collection or delivery.
          </p>
        </aside>
      </div>
    </div>
  );
}
