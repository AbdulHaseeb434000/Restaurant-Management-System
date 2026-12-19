"use client";

import clsx from "clsx";
import { AlertTriangle, ArrowLeft, ClipboardPaste, Loader2, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { money, ORDER_TYPE_LABEL } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { OrderReadResult, OrderType } from "@/lib/types";
import { Badge, Modal } from "./ui";

const EXAMPLE = "2 karahi half, 4 naan, 1 coke 1.5, deliver House 12 Model Town 0300 1234567";

/**
 * POS popup: paste an order from WhatsApp or a phone note, let the AI Order Assistant read it, check what it
 * found, then put it in the cart. Nothing is saved here: the cashier still saves / sends / takes payment.
 */
export default function OrderPasteModal({
  open,
  onClose,
  orderType,
  existingOrder,
  onApply,
}: {
  open: boolean;
  onClose: () => void;
  /** The order type selected on the POS, used when the text doesn't say. */
  orderType: OrderType;
  /** Adding to an order that already exists: its type and customer can't change from here. */
  existingOrder: boolean;
  onApply: (result: OrderReadResult) => void;
}) {
  const { data: status } = useApi<{ configured: boolean; model: string }>(open ? "/order-assistant/status" : null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<OrderReadResult | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setResult(null);
  }, [open]);

  const read = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await api.post<OrderReadResult>("/order-assistant/read", { text, order_type: orderType, existing_order: existingOrder }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const pasteFromClipboard = async () => {
    try {
      const t = await navigator.clipboard.readText();
      if (t) setText(t);
    } catch {
      /* clipboard blocked: the cashier can paste with Ctrl+V */
    }
  };

  const apply = () => {
    if (!result) return;
    onApply(result);
    setText("");
    setResult(null);
  };

  const notConfigured = status && !status.configured;
  const unsure = result?.lines.filter((l) => l.unsure).length ?? 0;
  const total = result?.lines.reduce((s, l) => s + l.unit_price * l.quantity, 0) ?? 0;

  const footer = result ? (
    <>
      <button className="btn-secondary" onClick={() => setResult(null)}>
        <ArrowLeft size={16} /> Back to text
      </button>
      <button className="btn-primary" disabled={!result.lines.length && !result.customer_phone && !result.customer_name} onClick={apply}>
        {result.lines.length ? `Add ${result.lines.length} line${result.lines.length === 1 ? "" : "s"} to cart` : "Use customer details"}
      </button>
    </>
  ) : (
    <>
      <button className="btn-secondary" onClick={onClose}>
        Cancel
      </button>
      <button className="btn-primary" disabled={busy || !text.trim() || !!notConfigured} onClick={read}>
        {busy ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />} {busy ? "Reading…" : "Read order"}
      </button>
    </>
  );

  return (
    <Modal open={open} onClose={busy ? () => undefined : onClose} title="Paste order text" size="lg" footer={footer}>
      {!result ? (
        <div className="space-y-3">
          <p className="text-sm text-slate-600">
            Paste an order from WhatsApp or a phone note, in English or Roman Urdu. The AI matches it to the menu and fills the cart for you to check.
            It never places the order.
          </p>
          {notConfigured && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800">
              The AI Order Assistant is off on this server. Ask the owner to set the AI provider&apos;s API key, or add the items by hand.
            </div>
          )}
          <textarea
            className="input min-h-[160px] font-mono text-sm"
            placeholder={EXAMPLE}
            value={text}
            maxLength={4000}
            autoFocus
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) read();
            }}
          />
          <div className="flex items-center justify-between text-xs text-slate-500">
            <button type="button" className="btn-ghost btn-sm" onClick={pasteFromClipboard}>
              <ClipboardPaste size={14} /> Paste from clipboard
            </button>
            <span>Ctrl + Enter to read · {text.length}/4000</span>
          </div>
          {error && <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {result.order_type && (
              <Badge color={existingOrder ? "gray" : "blue"}>
                {ORDER_TYPE_LABEL[result.order_type]}
                {result.order_type_guessed ? " (not stated)" : ""}
              </Badge>
            )}
            {result.customer_name && <span className="font-medium">{result.customer_name}</span>}
            {result.customer_phone && <span className="text-slate-600">{result.customer_phone}</span>}
            {result.known_customer && <Badge color="green">saved customer</Badge>}
          </div>
          {result.delivery_address && <div className="-mt-2 text-sm text-slate-600">{result.delivery_address}</div>}
          {existingOrder && (result.customer_name || result.order_type) && (
            <p className="text-xs text-slate-500">Adding to an existing order: only the items are added; its type and customer stay as they are.</p>
          )}

          <div>
            <h3 className="mb-1 text-sm font-semibold text-slate-700">Matched items</h3>
            {result.lines.length === 0 ? (
              <p className="text-sm text-slate-400">No menu items were matched.</p>
            ) : (
              <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                {result.lines.map((l, i) => (
                  <li key={i} className={clsx("flex items-start gap-3 px-3 py-2", l.unsure && "bg-amber-50")}>
                    <div className="min-w-0 flex-1">
                      <div className="text-sm font-medium">
                        {l.quantity} × {l.name}
                      </div>
                      {l.modifiers.length > 0 && (
                        <div className="text-xs text-slate-600">
                          {l.modifiers.map((m) => `${m.option_name}${m.price ? ` +${money(m.price, false)}` : ""}`).join(", ")}
                        </div>
                      )}
                      {l.notes && <div className="text-xs italic text-slate-500">“{l.notes}”</div>}
                      <div className="text-xs text-slate-400">from: {l.source_text || "—"}</div>
                      {l.unsure && (
                        <div className="mt-0.5 flex items-start gap-1 text-xs font-medium text-amber-800">
                          <AlertTriangle size={13} className="mt-0.5 shrink-0" /> Check this: {l.unsure_reason || "the AI was not sure"}
                        </div>
                      )}
                    </div>
                    <div className="text-right text-sm font-medium">{money(l.unit_price * l.quantity, false)}</div>
                  </li>
                ))}
              </ul>
            )}
            {result.lines.length > 0 && (
              <div className="mt-1 text-right text-xs text-slate-500">Items subtotal {money(total)} · tax and charges are added in the cart</div>
            )}
          </div>

          {result.unmatched.length > 0 && (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3">
              <h3 className="mb-1 flex items-center gap-1 text-sm font-semibold text-red-800">
                <AlertTriangle size={15} /> Not added ({result.unmatched.length}): add these by hand if needed
              </h3>
              <ul className="space-y-1 text-sm text-red-800">
                {result.unmatched.map((u, i) => (
                  <li key={i}>
                    <span className="font-medium">“{u.source_text}”</span>
                    {u.reason && <span> · {u.reason}</span>}
                    {u.candidates.length > 0 && <span className="text-red-700"> · maybe {u.candidates.map((c) => c.name).join(" or ")}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.order_notes && (
            <div className="text-sm">
              <span className="font-semibold text-slate-700">Order notes: </span>
              {result.order_notes}
            </div>
          )}
          {unsure > 0 && <p className="text-xs text-amber-800">{unsure} line(s) are marked “check this” in the cart too.</p>}
        </div>
      )}
    </Modal>
  );
}
