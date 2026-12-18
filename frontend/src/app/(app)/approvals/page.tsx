"use client";

import { Bot, Check, ExternalLink, History, Loader2, Pencil, ShieldCheck, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { AsyncButton, Badge, Empty, ErrorBox, PageHeader, PromptDialog, Spinner, StatusBadge, useConfirm, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, money, qty } from "@/lib/format";
import { useApi } from "@/lib/hooks";

// ------------------------------------------------------------------ types (only used on this screen)

interface ReorderLineDetail {
  item_id: number;
  item_name: string;
  unit_name: string;
  store_qty: number | null;
  reorder_level: number | null;
  on_order: number;
  last_purchase_price: number | null;
  quantity: number;
  unit_cost: number;
  line_total: number;
}

interface ReorderDetails {
  supplier_id: number;
  supplier_name: string;
  expected_date: string | null;
  lines: ReorderLineDetail[];
  total: number;
}

interface PriceDetails {
  menu_item_id: number;
  item_name: string;
  category_name: string;
  proposed_from_price: number;
  current_price: number | null;
  new_price: number;
  change_pct: number | null;
  cost_price: number;
  food_cost_pct_now: number | null;
  food_cost_pct_new: number | null;
  qty_sold_30_days: number;
  price_changed_since: boolean;
}

interface ProposalEvent {
  at: string;
  action: string;
  user_name: string | null;
  detail: string;
}

interface Proposal {
  id: number;
  proposal_no: string;
  kind: "reorder" | "price_change";
  kind_label: string;
  status: "pending" | "approved" | "rejected";
  agent: string;
  title: string;
  reason: string;
  payload: Record<string, unknown>;
  details: ReorderDetails | PriceDetails;
  requested_by_name: string | null;
  created_at: string;
  decided_by_name: string | null;
  decided_at: string | null;
  decision_note: string;
  result_type: string;
  result_id: number | null;
  result_no: string;
  events: ProposalEvent[];
}

interface AgentInfo {
  key: string;
  name: string;
  description: string;
  kind: string;
  tools: string[];
}

interface AgentsResponse {
  configured: boolean;
  model: string;
  agents: AgentInfo[];
}

const EVENT_LABEL: Record<string, string> = {
  created: "Suggested",
  edited: "Edited before approval",
  approved: "Approved",
  rejected: "Rejected",
  approve_failed: "Approval failed",
};

// ------------------------------------------------------------------ page

export default function ApprovalsPage() {
  const [tab, setTab] = useState<"pending" | "history">("pending");
  const agents = useApi<AgentsResponse>("/proposals/agents");
  const list = useApi<Proposal[]>("/proposals", { status: tab === "pending" ? "pending" : undefined });
  const shown = (list.data ?? []).filter((p) => (tab === "pending" ? p.status === "pending" : p.status !== "pending"));

  return (
    <div>
      <PageHeader
        title="Approvals"
        subtitle="AI agents suggest actions here. Nothing is ordered or changed until you approve it."
      />
      <AgentsPanel data={agents.data} error={agents.error} onDone={list.reload} />

      <div className="mb-3 flex gap-2">
        <button className={tab === "pending" ? "btn-primary" : "btn-secondary"} onClick={() => setTab("pending")}>
          <ShieldCheck size={16} /> Waiting for you
        </button>
        <button className={tab === "history" ? "btn-primary" : "btn-secondary"} onClick={() => setTab("history")}>
          <History size={16} /> Decided
        </button>
      </div>
      <ErrorBox message={list.error} />
      {!list.data ? (
        <Spinner />
      ) : shown.length === 0 ? (
        <div className="card">
          <Empty message={tab === "pending" ? "Nothing waiting for approval. Run an agent above to get suggestions." : "No decided proposals yet."} />
        </div>
      ) : (
        <div className="space-y-4">
          {shown.map((p) => (
            <ProposalCard key={p.id} p={p} onChanged={list.reload} />
          ))}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ running agents

function AgentsPanel({ data, error, onDone }: { data: AgentsResponse | null; error: string | null; onDone: () => void }) {
  const toast = useToast();
  const [requests, setRequests] = useState<Record<string, string>>({});
  const [running, setRunning] = useState<string | null>(null);
  const [summary, setSummary] = useState<{ agent: string; text: string } | null>(null);

  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const run = async (a: AgentInfo) => {
    setRunning(a.key);
    setSummary(null);
    try {
      const res = await api.post<{ summary: string; proposals: Proposal[] }>(`/proposals/agents/${a.key}/run`, {
        request: requests[a.key] ?? "",
      });
      setSummary({ agent: a.name, text: res.summary || "(no summary)" });
      toast(res.proposals.length ? `${a.name} made ${res.proposals.length} suggestion${res.proposals.length > 1 ? "s" : ""}` : `${a.name} had nothing to suggest`);
      onDone();
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setRunning(null);
    }
  };

  return (
    <div className="mb-5">
      {!data.configured && (
        <div className="card mb-3 border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <div className="font-semibold">The AI agents are switched off</div>
          <p className="mt-1">
            Add your AI provider&apos;s API key to the server&apos;s <code className="rounded bg-amber-100 px-1">.env</code> file as{" "}
            <code className="rounded bg-amber-100 px-1">OPENAI_API_KEY=...</code> and restart the backend. They use the same key and
            model ({data.model}) as Ask AI. Suggestions already here can still be approved or rejected.
          </p>
        </div>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {data.agents.map((a) => (
          <div key={a.key} className="card p-4">
            <div className="flex items-center gap-2">
              <Bot size={18} className="text-brand-600" />
              <div className="font-semibold text-slate-900">{a.name}</div>
            </div>
            <p className="mt-1 text-sm text-slate-500">{a.description} It can only suggest; you decide.</p>
            <div className="mt-3 flex gap-2">
              <input
                className="input"
                placeholder={a.key === "pricing" ? "Optional, e.g. focus on main courses" : "Optional, e.g. only dairy items"}
                value={requests[a.key] ?? ""}
                maxLength={1000}
                onChange={(e) => setRequests((r) => ({ ...r, [a.key]: e.target.value }))}
                disabled={!!running}
              />
              <button className="btn-primary shrink-0" disabled={!data.configured || !!running} onClick={() => run(a)}>
                {running === a.key ? <Loader2 size={16} className="animate-spin" /> : <Bot size={16} />}
                {running === a.key ? "Working…" : "Run"}
              </button>
            </div>
          </div>
        ))}
      </div>
      {summary && (
        <div className="card mt-3 p-4 text-sm">
          <div className="mb-1 flex items-center justify-between">
            <span className="font-semibold text-slate-900">{summary.agent} says</span>
            <button className="text-slate-400 hover:text-slate-600" onClick={() => setSummary(null)} aria-label="Close summary">
              <X size={16} />
            </button>
          </div>
          <p className="whitespace-pre-wrap text-slate-700">{summary.text}</p>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ one proposal

function ProposalCard({ p, onChanged }: { p: Proposal; onChanged: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [editing, setEditing] = useState(false);
  const [lines, setLines] = useState<{ item_id: number; quantity: string; unit_cost: string }[]>([]);
  const [newPrice, setNewPrice] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const pending = p.status === "pending";

  const startEdit = () => {
    if (p.kind === "reorder") {
      const d = p.details as ReorderDetails;
      setLines(d.lines.map((l) => ({ item_id: l.item_id, quantity: String(l.quantity), unit_cost: String(l.unit_cost) })));
    } else {
      setNewPrice(String((p.details as PriceDetails).new_price));
    }
    setEditing(true);
  };

  const changes = (): Record<string, unknown> | null => {
    if (!editing) return null;
    if (p.kind === "reorder") {
      const kept = lines.filter((l) => Number(l.quantity) > 0);
      return { lines: kept.map((l) => ({ item_id: l.item_id, quantity: Number(l.quantity), unit_cost: Number(l.unit_cost) })) };
    }
    return { new_price: Number(newPrice) };
  };

  const approve = async () => {
    const what =
      p.kind === "reorder"
        ? "This creates a purchase order for this supplier (managers' approval also approves the PO). Nothing is sent to the supplier."
        : "This changes the menu price straight away for new orders.";
    if (!(await confirm({ title: `Approve ${p.proposal_no}?`, message: what, confirmText: "Approve" }))) return;
    try {
      const res = await api.post<Proposal>(`/proposals/${p.id}/approve`, { changes: changes() });
      toast(`${p.proposal_no} approved${res.result_no ? `: ${res.result_no}` : ""}`);
      setEditing(false);
      onChanged();
    } catch (e) {
      toast((e as Error).message, "error");
      onChanged();
    }
  };

  const reject = async (note: string) => {
    try {
      await api.post(`/proposals/${p.id}/reject`, { note });
      toast(`${p.proposal_no} rejected`);
      setRejecting(false);
      onChanged();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  return (
    <div className="card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs text-slate-500">{p.proposal_no}</span>
            <Badge color={p.kind === "reorder" ? "blue" : "purple"}>{p.kind_label}</Badge>
            <StatusBadge status={p.status} />
          </div>
          <h3 className="mt-1 font-semibold text-slate-900">{p.title}</h3>
          <div className="text-xs text-slate-500">
            {p.agent} · {dateTime(p.created_at)}
            {p.requested_by_name ? ` · run by ${p.requested_by_name}` : ""}
          </div>
        </div>
        {pending && (
          <div className="flex flex-wrap gap-2">
            {!editing && (
              <button className="btn-secondary" onClick={startEdit}>
                <Pencil size={16} /> Edit
              </button>
            )}
            {editing && (
              <button className="btn-secondary" onClick={() => setEditing(false)}>
                Undo edits
              </button>
            )}
            <button className="btn-secondary" onClick={() => setRejecting(true)}>
              <X size={16} /> Reject
            </button>
            <AsyncButton onClick={approve}>
              <Check size={16} /> {editing ? "Approve with edits" : "Approve"}
            </AsyncButton>
          </div>
        )}
      </div>

      {p.reason && <p className="mt-3 rounded-lg bg-slate-50 p-3 text-sm text-slate-700">{p.reason}</p>}

      <div className="mt-3">
        {p.kind === "reorder" ? (
          <ReorderTable d={p.details as ReorderDetails} editing={editing} lines={lines} setLines={setLines} />
        ) : (
          <PriceTable d={p.details as PriceDetails} editing={editing} newPrice={newPrice} setNewPrice={setNewPrice} />
        )}
      </div>

      {!pending && (
        <div className="mt-3 text-sm text-slate-600">
          {p.status === "approved" ? "Approved" : "Rejected"} by {p.decided_by_name ?? "?"} · {dateTime(p.decided_at)}
          {p.decision_note && <> · “{p.decision_note}”</>}
          {p.result_type === "purchase_order" && p.result_id && (
            <>
              {" · "}
              <Link className="inline-flex items-center gap-1 text-brand-700 hover:underline" href={`/inventory/purchase-orders?view=${p.result_id}`}>
                {p.result_no} <ExternalLink size={12} />
              </Link>
            </>
          )}
          {p.result_type === "menu_item" && <> · price updated on {p.result_no}</>}
        </div>
      )}

      <button className="mt-2 text-xs text-slate-500 hover:underline" onClick={() => setShowLog((v) => !v)}>
        {showLog ? "Hide" : "Show"} history ({p.events.length})
      </button>
      {showLog && (
        <ul className="mt-1 space-y-1 text-xs text-slate-600">
          {p.events.map((e, i) => (
            <li key={i}>
              {dateTime(e.at)} · <span className="font-medium">{EVENT_LABEL[e.action] ?? e.action}</span>
              {e.user_name ? ` by ${e.user_name}` : ""}
              {e.detail ? ` · ${e.detail}` : ""}
            </li>
          ))}
        </ul>
      )}

      <PromptDialog
        open={rejecting}
        title={`Reject ${p.proposal_no}?`}
        message="Nothing will be ordered or changed. Your reason is kept in the history."
        label="Reason (optional)"
        requireText={false}
        confirmText="Reject"
        danger
        onConfirm={reject}
        onClose={() => setRejecting(false)}
      />
    </div>
  );
}

function ReorderTable({
  d,
  editing,
  lines,
  setLines,
}: {
  d: ReorderDetails;
  editing: boolean;
  lines: { item_id: number; quantity: string; unit_cost: string }[];
  setLines: (l: { item_id: number; quantity: string; unit_cost: string }[]) => void;
}) {
  const edit = (i: number, key: "quantity" | "unit_cost", value: string) =>
    setLines(lines.map((l, j) => (j === i ? { ...l, [key]: value } : l)));
  const editedTotal = lines.reduce((s, l) => s + Number(l.quantity || 0) * Number(l.unit_cost || 0), 0);
  return (
    <div className="overflow-x-auto">
      <div className="mb-1 text-sm text-slate-600">
        Supplier: <span className="font-medium text-slate-900">{d.supplier_name}</span>
        {d.expected_date && <> · wanted by {d.expected_date}</>}
      </div>
      <table className="table-base">
        <thead>
          <tr>
            <th>Item</th>
            <th className="text-right">In store</th>
            <th className="text-right">Reorder level</th>
            <th className="text-right">On order</th>
            <th className="text-right">Order qty</th>
            <th className="text-right">Unit cost</th>
            <th className="text-right">Total</th>
          </tr>
        </thead>
        <tbody>
          {d.lines.map((l, i) => (
            <tr key={l.item_id}>
              <td>{l.item_name}</td>
              <td className="text-right">{qty(l.store_qty)} {l.unit_name}</td>
              <td className="text-right">{qty(l.reorder_level)}</td>
              <td className="text-right">{qty(l.on_order)}</td>
              <td className="text-right">
                {editing ? (
                  <input className="input w-24 text-right" type="number" min="0" step="any" value={lines[i]?.quantity ?? ""}
                    onChange={(e) => edit(i, "quantity", e.target.value)} aria-label={`Quantity of ${l.item_name}`} />
                ) : (
                  `${qty(l.quantity)} ${l.unit_name}`
                )}
              </td>
              <td className="text-right">
                {editing ? (
                  <input className="input w-24 text-right" type="number" min="0" step="any" value={lines[i]?.unit_cost ?? ""}
                    onChange={(e) => edit(i, "unit_cost", e.target.value)} aria-label={`Unit cost of ${l.item_name}`} />
                ) : (
                  money(l.unit_cost)
                )}
              </td>
              <td className="text-right">{editing ? money(Number(lines[i]?.quantity || 0) * Number(lines[i]?.unit_cost || 0)) : money(l.line_total)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={6} className="text-right font-semibold">Total</td>
            <td className="text-right font-semibold">{money(editing ? editedTotal : d.total)}</td>
          </tr>
        </tfoot>
      </table>
      {editing && <p className="mt-1 text-xs text-slate-500">Set a quantity to 0 to leave that item out.</p>}
    </div>
  );
}

function PriceTable({
  d,
  editing,
  newPrice,
  setNewPrice,
}: {
  d: PriceDetails;
  editing: boolean;
  newPrice: string;
  setNewPrice: (v: string) => void;
}) {
  const price = editing ? Number(newPrice || 0) : d.new_price;
  const pctNew = d.cost_price > 0 && price > 0 ? (d.cost_price * 100) / price : null;
  return (
    <div>
      {d.price_changed_since && (
        <div className="mb-2 rounded-lg border border-amber-300 bg-amber-50 p-2 text-sm text-amber-900">
          The price was changed to {money(d.current_price)} after this was suggested, so it can't be approved. Reject it and run the agent again.
        </div>
      )}
      <div className="grid gap-3 text-sm sm:grid-cols-4">
        <Fact label="Item" value={`${d.item_name}${d.category_name ? ` (${d.category_name})` : ""}`} />
        <Fact label="Price now → new" value={
          editing ? (
            <span className="flex items-center gap-1">
              {money(d.proposed_from_price)} →
              <input className="input w-24 text-right" type="number" min="0" step="any" value={newPrice}
                onChange={(e) => setNewPrice(e.target.value)} aria-label="New price" />
            </span>
          ) : (
            `${money(d.proposed_from_price)} → ${money(d.new_price)}${d.change_pct !== null ? ` (${d.change_pct > 0 ? "+" : ""}${d.change_pct}%)` : ""}`
          )
        } />
        <Fact label="Food cost % now → new" value={
          d.food_cost_pct_now === null ? "No recipe cost" : `${d.food_cost_pct_now}% → ${pctNew === null ? "?" : pctNew.toFixed(1)}%`
        } />
        <Fact label="Sold, last 30 days" value={`${d.qty_sold_30_days}`} />
      </div>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="font-medium text-slate-900">{value}</div>
    </div>
  );
}
