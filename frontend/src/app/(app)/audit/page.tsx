"use client";

import { Bot, ChevronDown, ChevronRight } from "lucide-react";
import { Fragment, useEffect, useState } from "react";
import { Badge, Empty, ErrorBox, Field, PageHeader, Spinner } from "@/components/ui";
import { dateTime, daysAgo, isoDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { AuditEntry, AuditPage } from "@/lib/types";

const PAGE = 50;

const GROUPS: { key: string; label: string }[] = [
  { key: "", label: "All actions" },
  { key: "menu", label: "Menu and prices" },
  { key: "order", label: "Orders (discounts, voids, cancels)" },
  { key: "reservation", label: "Reservations" },
  { key: "waitlist", label: "Waitlist" },
  { key: "stock", label: "Stock adjustments" },
  { key: "purchase_order", label: "Purchase orders" },
  { key: "shift", label: "Shifts and cash" },
  { key: "user", label: "Users" },
  { key: "role", label: "Roles and permissions" },
  { key: "proposal", label: "AI approvals" },
  { key: "alert", label: "Alerts (acknowledge, dismiss)" },
  { key: "loss_scan", label: "Loss prevention scans" },
  { key: "order.payment_delete", label: "Removed payments" },
  { key: "settings", label: "Settings" },
  { key: "device", label: "Devices" },
  { key: "station", label: "Kitchen stations" },
  { key: "backup", label: "Backups" },
];

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "-";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "-";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function Changes({ e }: { e: AuditEntry }) {
  const keys = Array.from(new Set([...Object.keys(e.before ?? {}), ...Object.keys(e.after ?? {})]));
  if (!keys.length) return <p className="text-sm text-slate-500">No field details were recorded.</p>;
  return (
    <table className="text-sm">
      <thead>
        <tr className="text-left text-xs text-slate-500"><th className="pr-6">Field</th><th className="pr-6">Before</th><th>After</th></tr>
      </thead>
      <tbody>
        {keys.map((k) => (
          <tr key={k}>
            <td className="pr-6 font-medium">{k.replace(/_/g, " ")}</td>
            <td className="pr-6 text-slate-500">{show(e.before?.[k])}</td>
            <td>{show(e.after?.[k])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function AuditPageView() {
  const [dateFrom, setDateFrom] = useState(daysAgo(7));
  const [dateTo, setDateTo] = useState(isoDate());
  const [action, setAction] = useState("");
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const { data, error } = useApi<AuditPage>("/audit", {
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    action: action || undefined,
    source: source || undefined,
    q: q.trim() || undefined,
    limit: PAGE,
    offset,
  });
  const filter = <T,>(set: (v: T) => void) => (v: T) => { set(v); setOffset(0); };
  // links from elsewhere (e.g. an alert's "Open removed payments") can open the log for an exact filter
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    const from = p.get("date_from");
    const to = p.get("date_to");
    const act = p.get("action");
    if (from && /^\d{4}-\d{2}-\d{2}$/.test(from)) setDateFrom(from);
    if (to && /^\d{4}-\d{2}-\d{2}$/.test(to)) setDateTo(to);
    if (act && GROUPS.some((g) => g.key === act)) setAction(act);
  }, []);

  const total = data?.total ?? 0;
  return (
    <div>
      <PageHeader title="Audit Log" subtitle="Who changed what, and when. Entries can't be edited or deleted." />
      <div className="card mb-4 grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-5">
        <Field label="From"><input type="date" className="input" value={dateFrom} onChange={(e) => filter(setDateFrom)(e.target.value)} /></Field>
        <Field label="To"><input type="date" className="input" value={dateTo} onChange={(e) => filter(setDateTo)(e.target.value)} /></Field>
        <Field label="Action">
          <select className="input" value={action} onChange={(e) => filter(setAction)(e.target.value)}>
            {GROUPS.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
          </select>
        </Field>
        <Field label="Done by">
          <select className="input" value={source} onChange={(e) => filter(setSource)(e.target.value)}>
            <option value="">Anyone</option>
            <option value="user">Staff</option>
            <option value="agent">AI agents</option>
            <option value="system">System</option>
          </select>
        </Field>
        <Field label="Search"><input className="input" placeholder="Name, item, order..." value={q} onChange={(e) => filter(setQ)(e.target.value)} /></Field>
      </div>
      <ErrorBox message={error} />
      <div className="card overflow-x-auto">
        {!data ? <Spinner /> : data.items.length === 0 ? <Empty message="No entries match these filters." /> : (
          <table className="table-base">
            <thead><tr><th /><th>When</th><th>Who</th><th>Action</th><th>What</th></tr></thead>
            <tbody>
              {data.items.map((e) => (
                <Fragment key={e.id}>
                  <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === e.id ? null : e.id)}>
                    <td className="w-6 text-slate-400">{open === e.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</td>
                    <td className="whitespace-nowrap">{dateTime(e.created_at)}</td>
                    <td className="whitespace-nowrap">
                      <div className="font-medium">{e.user_name || "System"}</div>
                      <div className="text-xs capitalize text-slate-500">{e.user_role}</div>
                    </td>
                    <td className="whitespace-nowrap">
                      {e.action_label}
                      {e.source === "agent" && <span className="ml-2"><Badge color="purple"><Bot size={11} className="mr-1" />{e.agent || "AI"}</Badge></span>}
                    </td>
                    <td>{e.summary}</td>
                  </tr>
                  {open === e.id && (
                    <tr><td /><td colSpan={4} className="bg-slate-50"><Changes e={e} /></td></tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {total > PAGE && (
        <div className="mt-3 flex items-center justify-between text-sm text-slate-600">
          <span>{offset + 1}-{Math.min(offset + PAGE, total)} of {total}</span>
          <div className="flex gap-2">
            <button className="btn-secondary btn-sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
            <button className="btn-secondary btn-sm" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        </div>
      )}
    </div>
  );
}
