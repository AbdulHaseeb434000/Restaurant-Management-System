"use client";

import clsx from "clsx";
import { Bike, Check, ExternalLink, Globe, MessageCircle, ShoppingBag, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge, Empty, ErrorBox, PageHeader, PromptDialog, Spinner, useConfirm, useToast } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { dateTime, minutesSince, money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { OnlineOrder, OnlineOrdersSummary } from "@/lib/types";

const TABS = [
  { key: "pending", label: "Waiting" },
  { key: "accepted", label: "Accepted" },
  { key: "rejected", label: "Rejected" },
] as const;

type Tab = (typeof TABS)[number]["key"];

export default function OnlineOrdersPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const [tab, setTab] = useState<Tab>("pending");
  const list = useApi<OnlineOrder[]>("/online-orders", { status: tab, limit: 100 }, { refreshMs: 10000 });
  const summary = useApi<OnlineOrdersSummary>("/online-orders/summary", undefined, { refreshMs: 30000 });
  const [rejecting, setRejecting] = useState<OnlineOrder | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  const reload = () => {
    list.reload();
    summary.reload();
  };

  const accept = async (o: OnlineOrder, acceptNewTotal = false) => {
    setBusy(o.id);
    try {
      const r = await api.post<{ order_no: string }>(`/online-orders/${o.id}/accept`, { accept_new_total: acceptNewTotal });
      toast(`${o.ref} accepted as ${r.order_no} and sent to the kitchen`);
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.message.startsWith("Prices changed")) {
        if (await confirm({ title: "Prices changed", message: e.message, confirmText: "Accept at new total" })) {
          await accept(o, true);
        }
      } else {
        toast((e as Error).message, "error");
        reload();
      }
    } finally {
      setBusy(null);
    }
  };

  const reject = async (reason: string) => {
    if (!rejecting) return;
    try {
      await api.post(`/online-orders/${rejecting.id}/reject`, { reason });
      toast(`${rejecting.ref} rejected`);
      setRejecting(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const s = summary.data;
  return (
    <div>
      <PageHeader
        title="Online Orders"
        subtitle="Orders customers placed by web chat or WhatsApp. Nothing goes to the kitchen until you accept it."
        actions={
          <a href="/order" target="_blank" rel="noreferrer" className="btn-secondary">
            <ExternalLink size={16} /> Open customer chat
          </a>
        }
      />
      {s && (!s.enabled || !s.ai_configured) && (
        <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          {!s.ai_configured
            ? "Customer chat is off: no AI provider is set up on the server (OPENAI_API_KEY in .env)."
            : <>Customer chat is switched off. Turn it on under <Link href="/settings" className="underline">Settings → Online ordering</Link>.</>}
        </div>
      )}
      {s && (
        <p className="mb-3 text-xs text-slate-500">
          WhatsApp: {s.whatsapp_configured ? "connected" : "not set up (see README, WhatsApp ordering)"}
        </p>
      )}

      <div className="mb-4 flex gap-2">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={clsx("rounded-full px-4 py-1.5 text-sm font-medium", tab === t.key ? "bg-brand-600 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200")}
            onClick={() => setTab(t.key)}
          >
            {t.label}
            {t.key === "pending" && s ? ` (${s.pending})` : ""}
          </button>
        ))}
      </div>

      <ErrorBox message={list.error} />
      {!list.data && <Spinner />}
      {list.data && list.data.length === 0 && (
        <Empty message={tab === "pending" ? "No online orders waiting." : "Nothing here yet."} />
      )}
      <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
        {list.data?.map((o) => (
          <div key={o.id} className="card flex flex-col p-4">
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 font-semibold">
                  {o.ref}
                  <Badge color={o.order_type === "delivery" ? "blue" : "gray"}>
                    {o.order_type === "delivery" ? <><Bike size={12} className="mr-1 inline" />Delivery</> : <><ShoppingBag size={12} className="mr-1 inline" />Takeaway</>}
                  </Badge>
                  <span className="text-xs font-normal text-slate-500">
                    {o.channel === "whatsapp" ? <><MessageCircle size={12} className="inline" /> WhatsApp</> : <><Globe size={12} className="inline" /> Web chat</>}
                  </span>
                </div>
                <div className="text-xs text-slate-500">
                  {dateTime(o.created_at)}
                  {o.status === "pending" && ` · waiting ${minutesSince(o.created_at)} min`}
                </div>
              </div>
              <div className="text-right text-lg font-bold">{money(o.total)}</div>
            </div>

            <div className="mt-3 text-sm">
              <div className="font-medium">{o.customer_name}</div>
              <div className="text-slate-600">{o.customer_phone}</div>
              {o.order_type === "delivery" && <div className="text-slate-600">{o.delivery_address}</div>}
              {o.notes && <div className="mt-1 rounded bg-amber-50 px-2 py-1 text-amber-800">Note: {o.notes}</div>}
            </div>

            <table className="mt-3 w-full text-sm">
              <tbody>
                {o.lines.map((ln, i) => (
                  <tr key={i} className="border-t border-slate-100 align-top">
                    <td className="py-1 pr-2 font-medium">{ln.quantity}×</td>
                    <td className="py-1">
                      {ln.name}
                      {ln.modifiers.length > 0 && <div className="text-xs text-slate-500">{ln.modifiers.map((m) => m.option_name).join(", ")}</div>}
                      {ln.notes && <div className="text-xs text-amber-700">{ln.notes}</div>}
                    </td>
                    <td className="py-1 text-right">{money(ln.line_total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-2 space-y-0.5 border-t border-slate-200 pt-2 text-xs text-slate-500">
              <div className="flex justify-between"><span>Subtotal</span><span>{money(o.subtotal)}</span></div>
              {o.tax_amount > 0 && <div className="flex justify-between"><span>Tax</span><span>{money(o.tax_amount)}</span></div>}
              {o.delivery_fee > 0 && <div className="flex justify-between"><span>Delivery fee</span><span>{money(o.delivery_fee)}</span></div>}
            </div>

            <div className="mt-auto pt-4">
              {o.status === "pending" ? (
                <div className="flex gap-2">
                  <button className="btn-primary flex-1" disabled={busy === o.id} onClick={() => accept(o)}>
                    <Check size={16} /> Accept & send to kitchen
                  </button>
                  <button className="btn-secondary" disabled={busy === o.id} onClick={() => setRejecting(o)}>
                    <X size={16} /> Reject
                  </button>
                </div>
              ) : o.status === "accepted" ? (
                <div className="text-sm text-emerald-700">
                  Accepted by {o.decided_by} as{" "}
                  <Link href="/orders" className="font-medium underline">{o.order_no}</Link>
                </div>
              ) : (
                <div className="text-sm text-red-700">Rejected by {o.decided_by}: {o.reject_reason}</div>
              )}
            </div>
          </div>
        ))}
      </div>

      <PromptDialog
        open={!!rejecting}
        title={`Reject ${rejecting?.ref ?? ""}?`}
        message="The customer sees this reason."
        label="Reason"
        confirmText="Reject order"
        danger
        requireText
        onConfirm={reject}
        onClose={() => setRejecting(null)}
      />
    </div>
  );
}
