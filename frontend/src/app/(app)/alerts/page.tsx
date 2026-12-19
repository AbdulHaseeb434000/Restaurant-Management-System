"use client";

import clsx from "clsx";
import {
  AlertTriangle,
  Banknote,
  Bot,
  Check,
  ChefHat,
  ChevronDown,
  ChevronRight,
  Clock,
  Percent,
  RefreshCw,
  RotateCcw,
  ScanSearch,
  Scale,
  Undo2,
  Users,
  X,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { AsyncButton, Badge, Empty, ErrorBox, Field, PageHeader, PromptDialog, Spinner, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { dateOnly, dateTime, daysAgo, isoDate, timeOnly } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Kind = "discount" | "void" | "refund" | "cash_shift" | "ingredient_variance" | "kitchen_delay" | "staffing";
type Status = "open" | "acknowledged" | "dismissed" | "resolved";
type Severity = "info" | "warning" | "critical";

interface AlertItem {
  id: number;
  kind: Kind;
  category: "loss" | "operations";
  severity: Severity;
  status: Status;
  business_date: string;
  title: string;
  summary: string;
  explanation: string;
  explained_by: string;
  facts: Record<string, unknown>;
  staff_name: string;
  station_name: string;
  link: { key: string; label: string; href: string } | null;
  created_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by_name: string | null;
  dismissed_at: string | null;
  dismissed_by_name: string | null;
  dismiss_reason: string;
  resolved_at: string | null;
  waiting_minutes: number | null;
}

interface LossScan {
  id: number;
  business_date: string;
  trigger: "scheduled" | "manual";
  status: "running" | "ok" | "error";
  requested_by_name: string | null;
  findings: number;
  new_alerts: number;
  explained: number;
  ai_status: "off" | "ok" | "error" | "skipped";
  error: string;
  started_at: string | null;
  finished_at: string | null;
}

interface AlertsResponse {
  ai_configured: boolean;
  scan_enabled: boolean;
  scan_time: string;
  kitchen_delay_minutes: number;
  today: string;
  running: boolean;
  last_scan: LossScan | null;
  counts: Record<string, number>;
  alerts: AlertItem[];
}

const KIND: Record<Kind, { label: string; icon: React.ElementType }> = {
  discount: { label: "Discounts", icon: Percent },
  void: { label: "Voids & cancellations", icon: X },
  refund: { label: "Removed payments", icon: Undo2 },
  cash_shift: { label: "Cash over / short", icon: Banknote },
  ingredient_variance: { label: "Ingredient variance", icon: Scale },
  kitchen_delay: { label: "Kitchen delay", icon: ChefHat },
  staffing: { label: "Staffing", icon: Users },
};

const SEVERITY: Record<Severity, { strip: string; icon: string; badge: "blue" | "yellow" | "red"; label: string }> = {
  info: { strip: "border-l-sky-400", icon: "text-sky-600", badge: "blue", label: "FYI" },
  warning: { strip: "border-l-amber-400", icon: "text-amber-600", badge: "yellow", label: "Needs a look" },
  critical: { strip: "border-l-red-500", icon: "text-red-600", badge: "red", label: "Urgent" },
};

const STATUS_BADGE: Record<Status, { color: "orange" | "blue" | "gray" | "green"; label: string }> = {
  open: { color: "orange", label: "Open" },
  acknowledged: { color: "blue", label: "Acknowledged" },
  dismissed: { color: "gray", label: "Dismissed" },
  resolved: { color: "green", label: "Cleared" },
};

const TABS: { key: string; label: string }[] = [
  { key: "active", label: "Needs attention" },
  { key: "open", label: "Open" },
  { key: "acknowledged", label: "Acknowledged" },
  { key: "dismissed", label: "Dismissed" },
  { key: "resolved", label: "Cleared" },
  { key: "all", label: "All" },
];

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "-";
  if (typeof v === "number") return v.toLocaleString(undefined, { maximumFractionDigits: 3 });
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}

/** Every figure behind an alert, as the app found it. */
function Facts({ a }: { a: AlertItem }) {
  const scalars = Object.entries(a.facts).filter(([k, v]) => v === null || typeof v !== "object" || k === "adjusted_out_by_reason");
  const hours = Array.isArray(a.facts.hours) ? (a.facts.hours as Record<string, unknown>[]) : null;
  const items = Array.isArray(a.facts.items) ? (a.facts.items as Record<string, unknown>[]) : null;
  return (
    <div className="mt-2 rounded-lg bg-slate-50 p-3 text-sm">
      <table>
        <tbody>
          {scalars.map(([k, v]) => (
            <tr key={k}>
              <td className="pr-6 align-top text-slate-500">{k.replace(/_/g, " ")}</td>
              <td>{k === "adjusted_out_by_reason" && v && typeof v === "object"
                ? Object.entries(v as Record<string, number>).map(([r, q]) => `${r.replace(/_/g, " ")} ${show(q)}`).join(", ") || "-"
                : show(v)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {items && (
        <ul className="mt-2 list-inside list-disc text-slate-700">
          {items.map((i, n) => <li key={n}>{show(i.quantity)}× {show(i.name)} ({show(i.status)})</li>)}
        </ul>
      )}
      {hours && (
        <table className="mt-2">
          <thead><tr className="text-left text-xs text-slate-500"><th className="pr-6">Hour</th><th className="pr-6">Orders</th><th className="pr-6">On the roster</th><th>Orders per person</th></tr></thead>
          <tbody>
            {hours.map((h) => (
              <tr key={String(h.hour)} className={h.short_staffed ? "font-semibold text-amber-700" : ""}>
                <td className="pr-6">{show(h.hour)}</td><td className="pr-6">{show(h.orders)}</td>
                <td className="pr-6">{show(h.staff_scheduled)}</td><td>{show(h.orders_per_person)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function AlertCard({ a, onChanged, onDismiss }: { a: AlertItem; onChanged: () => void; onDismiss: (a: AlertItem) => void }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const sev = SEVERITY[a.severity] ?? SEVERITY.info;
  const kind = KIND[a.kind] ?? { label: a.kind, icon: AlertTriangle };
  const Icon = kind.icon;
  const st = STATUS_BADGE[a.status];
  const act = async (path: string, done: string) => {
    try {
      await api.post(`/alerts/${a.id}/${path}`);
      toast(done, "success");
      onChanged();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  return (
    <div className={clsx("card border-l-4 p-4", sev.strip, a.status === "dismissed" || a.status === "resolved" ? "opacity-75" : "")}>
      <div className="flex flex-wrap items-start gap-3">
        <Icon size={20} className={clsx("mt-0.5 shrink-0", sev.icon)} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{a.title}</span>
            <Badge color={sev.badge}>{sev.label}</Badge>
            <Badge color={st.color}>{st.label}</Badge>
          </div>
          <div className="mt-0.5 text-xs text-slate-500">
            {kind.label} · {a.kind === "kitchen_delay" ? `raised ${timeOnly(a.created_at)}` : dateOnly(a.business_date)}
            {a.staff_name && ` · ${a.staff_name}`}
            {a.station_name && ` · ${a.station_name}`}
            {a.waiting_minutes !== null && (
              <span className={clsx("ml-1 font-semibold", a.status === "resolved" ? "text-slate-500" : "text-red-600")}>
                <Clock size={12} className="mb-0.5 ml-1 mr-0.5 inline" />
                {a.status === "resolved" ? `waited ${a.waiting_minutes} min` : `waiting ${a.waiting_minutes} min`}
              </span>
            )}
          </div>
          {a.explanation ? (
            <p className="mt-2 text-sm text-slate-700">
              <Bot size={14} className="mb-0.5 mr-1 inline text-violet-600" />
              {a.explanation}
            </p>
          ) : (
            <p className="mt-2 text-sm text-slate-700">{a.summary}</p>
          )}
          {a.explanation && <p className="mt-1 text-xs text-slate-500">The app found: {a.summary}</p>}
          {a.status === "dismissed" && (
            <p className="mt-2 text-xs text-slate-500">
              Dismissed by {a.dismissed_by_name ?? "a manager"} on {dateTime(a.dismissed_at)}: {a.dismiss_reason}
            </p>
          )}
          {a.status === "acknowledged" && (
            <p className="mt-2 text-xs text-slate-500">Acknowledged by {a.acknowledged_by_name ?? "a manager"} on {dateTime(a.acknowledged_at)}</p>
          )}
          {a.status === "resolved" && <p className="mt-2 text-xs text-slate-500">Cleared by the app at {dateTime(a.resolved_at)} once the kitchen finished the ticket.</p>}
          <button className="mt-2 flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-800" onClick={() => setOpen(!open)}>
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Figures
          </button>
          {open && <Facts a={a} />}
        </div>
        <div className="flex flex-wrap gap-2">
          {a.link && <Link href={a.link.href} className="btn-secondary btn-sm">{a.link.label}</Link>}
          {a.status === "open" && (
            <AsyncButton className="btn-secondary btn-sm" onClick={() => act("acknowledge", "Alert acknowledged")}>
              <Check size={14} /> Acknowledge
            </AsyncButton>
          )}
          {(a.status === "open" || a.status === "acknowledged") && (
            <button className="btn-secondary btn-sm" onClick={() => onDismiss(a)}>
              <X size={14} /> Dismiss
            </button>
          )}
          {(a.status === "acknowledged" || a.status === "dismissed") && (
            <AsyncButton className="btn-ghost btn-sm" onClick={() => act("reopen", "Alert reopened")}>
              <RotateCcw size={14} /> Reopen
            </AsyncButton>
          )}
        </div>
      </div>
    </div>
  );
}

function ScanLine({ data }: { data: AlertsResponse }) {
  const s = data.last_scan;
  const schedule = data.scan_enabled ? `Runs every night at ${data.scan_time} for the day before.` : "The nightly scan is off in Settings.";
  if (!s) return <p className="text-sm text-slate-500">No loss prevention scan yet. {schedule}</p>;
  if (s.status === "running") return <p className="text-sm text-slate-500">Scanning {dateOnly(s.business_date)}...</p>;
  return (
    <div className="space-y-2">
      <p className="text-sm text-slate-500">
        Last scan of {dateOnly(s.business_date)} ({s.trigger === "manual" ? `run by ${s.requested_by_name ?? "a manager"}` : "scheduled"},{" "}
        {dateTime(s.finished_at)}): {s.findings} finding{s.findings === 1 ? "" : "s"}, {s.new_alerts} new
        {s.explained > 0 && `, ${s.explained} explained by AI`}. {schedule}
      </p>
      {s.status === "error" && (
        <p className="flex items-start gap-2 rounded-lg bg-red-50 p-3 text-sm text-red-800">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" /> The scan didn&apos;t finish: {s.error}
        </p>
      )}
      {s.status === "ok" && s.ai_status === "error" && (
        <p className="flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-800">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" /> The alerts were found, but the AI explanations failed: {s.error} The app&apos;s own summary is shown instead.
        </p>
      )}
    </div>
  );
}

/** Loss Prevention and Operations Monitor alerts (permission alerts.view). Alerts never change orders, stock or cash. */
export default function AlertsPage() {
  const toast = useToast();
  const [status, setStatus] = useState("active");
  const [category, setCategory] = useState("");
  const [scanDay, setScanDay] = useState(daysAgo(1));
  const [dismissing, setDismissing] = useState<AlertItem | null>(null);
  const { data, error, reload, loading } = useApi<AlertsResponse>("/alerts", { status, category }, { refreshMs: 30000 });

  const runScan = async () => {
    try {
      const r = await api.post<AlertsResponse & { scan_id: number }>("/alerts/scan", { business_date: scanDay });
      const s = r.last_scan;
      toast(s?.status === "ok" ? `Scan of ${dateOnly(scanDay)}: ${s.findings} finding${s.findings === 1 ? "" : "s"}, ${s.new_alerts} new` : "The scan didn't finish", s?.status === "ok" ? "success" : "error");
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  const dismiss = async (reason: string) => {
    if (!dismissing) return;
    try {
      await api.post(`/alerts/${dismissing.id}/dismiss`, { reason });
      toast("Alert dismissed", "success");
      setDismissing(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const c = data?.counts ?? {};
  return (
    <div>
      <PageHeader
        title="Alerts"
        subtitle="Loss prevention findings and kitchen delays for managers to look at. Alerts are findings, not accusations, and never change orders, stock or cash."
        actions={
          <>
            <input type="date" className="input w-auto" value={scanDay} max={isoDate()} onChange={(e) => setScanDay(e.target.value)} title="Day to scan" />
            <AsyncButton className="btn-primary" onClick={runScan} disabled={!scanDay || data?.running}>
              <ScanSearch size={16} /> {data?.running ? "Scanning..." : "Run scan"}
            </AsyncButton>
            <button className="btn-secondary" onClick={reload} disabled={loading}>
              <RefreshCw size={16} className={loading ? "animate-spin" : ""} /> Refresh
            </button>
          </>
        }
      />
      <ErrorBox message={error} />
      {data && (
        <div className="card mb-4 space-y-3 p-4">
          <div className="grid gap-3 sm:grid-cols-4">
            <div><div className="text-xs text-slate-500">Open</div><div className="text-2xl font-bold">{c.open ?? 0}</div></div>
            <div><div className="text-xs text-slate-500">Acknowledged</div><div className="text-2xl font-bold">{c.acknowledged ?? 0}</div></div>
            <div><div className="text-xs text-slate-500">Loss prevention (open)</div><div className="text-2xl font-bold">{c.loss_active ?? 0}</div></div>
            <div><div className="text-xs text-slate-500">Kitchen & staffing (open)</div><div className="text-2xl font-bold">{c.operations_active ?? 0}</div></div>
          </div>
          <ScanLine data={data} />
          <p className="text-xs text-slate-400">
            Kitchen tickets are late after {data.kitchen_delay_minutes > 0 ? `${data.kitchen_delay_minutes} minutes` : "(off in Settings)"}; those alerts clear by themselves when the ticket is ready.
            {data.ai_configured
              ? " New loss alerts get a short AI explanation; every figure in it is checked against the alert's own figures."
              : " No AI provider is set up, so alerts show the app's own summary. Detection works the same."}
          </p>
        </div>
      )}
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <div className="flex flex-wrap gap-1">
          {TABS.map((t) => (
            <button key={t.key} className={status === t.key ? "btn-primary btn-sm" : "btn-secondary btn-sm"} onClick={() => setStatus(t.key)}>
              {t.label}
            </button>
          ))}
        </div>
        <Field label="Type" className="w-56">
          <select className="input" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All alerts</option>
            <option value="loss">Loss prevention</option>
            <option value="operations">Kitchen & staffing</option>
          </select>
        </Field>
      </div>
      {!data ? (
        <Spinner />
      ) : data.alerts.length === 0 ? (
        <div className="card"><Empty message={status === "active" ? "Nothing needs attention right now." : "No alerts match."} /></div>
      ) : (
        <div className="space-y-3">
          {data.alerts.map((a) => (
            <AlertCard key={a.id} a={a} onChanged={reload} onDismiss={setDismissing} />
          ))}
        </div>
      )}
      <PromptDialog
        open={!!dismissing}
        title="Dismiss this alert?"
        message={dismissing ? `${dismissing.title}. Say what you found, so the next manager knows why it was closed. This is kept in the Audit Log.` : ""}
        label="Reason (at least 3 characters)"
        confirmText="Dismiss alert"
        requireText
        onConfirm={dismiss}
        onClose={() => setDismissing(null)}
      />
    </div>
  );
}
