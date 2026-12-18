"use client";

import { Ban, CheckCircle2, ClipboardList, Eye, Lock, PackageCheck, Pencil, Plus, Printer, Send } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import ExportButton from "@/components/ExportButton";
import LineEditor, { EditableLine, validLines } from "@/components/LineEditor";
import { Badge, Empty, ErrorBox, Field, Modal, PageHeader, PromptDialog, Spinner, StatusBadge, useConfirm, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { FLAG_LABEL, purchaseOrdersSheets } from "@/lib/exports";
import { dateOnly, dateTime, daysAgo, isoDate, money, qty } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { InventoryItem, POStatus, Purchase, PurchaseOrder, ReorderSuggestion, Supplier } from "@/lib/types";

const STATUSES: POStatus[] = ["draft", "approved", "sent", "partially_received", "received", "closed", "cancelled"];
const RECEIVABLE: POStatus[] = ["approved", "sent", "partially_received"];

interface EditorState {
  po?: PurchaseOrder; // editing an existing draft
  supplierId?: number | "";
  lines?: EditableLine[];
  source?: "manual" | "reorder";
}

export default function PurchaseOrdersPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <PurchaseOrders />
    </Suspense>
  );
}

function PurchaseOrders() {
  const toast = useToast();
  const confirm = useConfirm();
  const { can } = useAuth();
  const isManager = can("purchase_orders.approve");
  const params = useSearchParams();
  const [dateFrom, setDateFrom] = useState(daysAgo(60));
  const [dateTo, setDateTo] = useState(isoDate());
  const [supplierId, setSupplierId] = useState("");
  const [status, setStatus] = useState("");
  const { data, error, reload } = useApi<PurchaseOrder[]>("/inventory/purchase-orders", {
    date_from: dateFrom, date_to: dateTo, supplier_id: supplierId || undefined, status: status || undefined,
  });
  const { data: suppliers } = useApi<Supplier[]>("/inventory/suppliers");
  const { data: items, reload: reloadItems } = useApi<InventoryItem[]>("/inventory/items");

  const [editor, setEditor] = useState<EditorState | null>(null);
  const [picking, setPicking] = useState(false);
  const [viewId, setViewId] = useState<number | null>(null);
  const [receiving, setReceiving] = useState<PurchaseOrder | null>(null);
  const [cancelling, setCancelling] = useState<PurchaseOrder | null>(null);
  const [closing, setClosing] = useState<PurchaseOrder | null>(null);

  const view = useMemo(() => (data ?? []).find((p) => p.id === viewId) ?? null, [data, viewId]);

  useEffect(() => {
    if (params.get("new") === "1") setEditor({});
    if (params.get("reorder") === "1") setPicking(true);
    const view = Number(params.get("view"));
    if (view) setViewId(view); // opened from another screen, e.g. an approved AI proposal
  }, [params]);

  const openValue = (data ?? []).filter((p) => RECEIVABLE.includes(p.status)).reduce((s, p) => s + p.total - p.received_value, 0);
  const toApprove = (data ?? []).filter((p) => p.status === "draft").length;

  const act = async (po: PurchaseOrder, action: "approve" | "send", message: string) => {
    try {
      await api.post(`/inventory/purchase-orders/${po.id}/${action}`);
      toast(message);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const approve = async (po: PurchaseOrder) => {
    if (!(await confirm({ title: `Approve ${po.po_no}?`, message: `${po.supplier_name} · ${money(po.total)}. The PO can no longer be edited after approval.`, confirmText: "Approve" }))) return;
    act(po, "approve", `${po.po_no} approved`);
  };

  const printPo = (po: PurchaseOrder) => window.open(`/print/po/${po.id}`, "_blank");

  const markSent = async (po: PurchaseOrder) => {
    if (!(await confirm({ title: `Mark ${po.po_no} as sent?`, message: "Use this after you have printed or shared the PO with the supplier yourself. The app does not contact the supplier.", confirmText: "Mark as sent" }))) return;
    act(po, "send", `${po.po_no} marked as sent`);
  };

  return (
    <div>
      <PageHeader
        title="Purchase Orders"
        subtitle={`${data?.length ?? 0} orders · ${money(openValue)} still to arrive${toApprove ? ` · ${toApprove} draft${toApprove > 1 ? "s" : ""} to approve` : ""}`}
        actions={
          <>
            <ExportButton filename="Purchase orders" sheets={() => purchaseOrdersSheets(data ?? [])} disabled={!data?.length} />
            <button className="btn-secondary" onClick={() => setPicking(true)}><ClipboardList size={16} /> From reorder list</button>
            <button className="btn-primary" onClick={() => setEditor({})}><Plus size={16} /> New PO</button>
          </>
        }
      />
      <div className="card mb-4 flex flex-wrap gap-3 p-3">
        <input className="input w-auto" type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} aria-label="From" />
        <input className="input w-auto" type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} aria-label="To" />
        <select className="input w-auto" value={supplierId} onChange={(e) => setSupplierId(e.target.value)} aria-label="Supplier">
          <option value="">All suppliers</option>
          {(suppliers ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <select className="input w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
        </select>
      </div>
      <ErrorBox message={error} />
      <div className="card overflow-x-auto">
        {!data ? <Spinner /> : data.length === 0 ? <Empty message="No purchase orders in this period." /> : (
          <table className="table-base">
            <thead><tr><th>PO #</th><th>Date</th><th>Expected</th><th>Supplier</th><th className="text-right">Lines</th><th className="text-right">Ordered</th><th className="text-right">Received</th><th>Status</th><th /></tr></thead>
            <tbody>
              {data.map((p) => (
                <tr key={p.id}>
                  <td className="font-medium">{p.po_no}{p.source !== "manual" && <span className="ml-1 text-xs text-slate-400">({p.source})</span>}</td>
                  <td>{dateOnly(p.order_date)}</td>
                  <td>{p.expected_date ? dateOnly(p.expected_date) : "-"}</td>
                  <td>{p.supplier_name}</td>
                  <td className="text-right">{p.items.length}</td>
                  <td className="text-right">{money(p.total)}</td>
                  <td className="text-right">{p.received_value ? money(p.received_value) : "-"}</td>
                  <td><StatusBadge status={p.status} /></td>
                  <td className="whitespace-nowrap text-right">
                    <button className="btn-ghost btn-sm" aria-label="View" onClick={() => setViewId(p.id)}><Eye size={14} /></button>
                    {p.status === "draft" && <button className="btn-ghost btn-sm" title="Edit" onClick={() => setEditor({ po: p })}><Pencil size={14} /></button>}
                    {p.status === "draft" && isManager && <button className="btn-ghost btn-sm text-emerald-700" title="Approve" onClick={() => approve(p)}><CheckCircle2 size={14} /></button>}
                    {p.status !== "draft" && p.status !== "cancelled" && <button className="btn-ghost btn-sm" title="Print" onClick={() => printPo(p)}><Printer size={14} /></button>}
                    {RECEIVABLE.includes(p.status) && <button className="btn-ghost btn-sm text-brand-700" title="Receive goods" onClick={() => setReceiving(p)}><PackageCheck size={14} /></button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <POEditor
        state={editor}
        suppliers={(suppliers ?? []).filter((s) => s.is_active)}
        items={items ?? []}
        onClose={() => setEditor(null)}
        onSaved={(po) => {
          setEditor(null);
          reload();
          setViewId(po.id);
        }}
      />

      <ReorderPicker
        open={picking}
        suppliers={(suppliers ?? []).filter((s) => s.is_active)}
        onClose={() => setPicking(false)}
        onPick={(supplier, lines) => {
          setPicking(false);
          setEditor({ supplierId: supplier, lines, source: "reorder" });
        }}
      />

      <Modal open={!!view} onClose={() => setViewId(null)} title={`${view?.po_no ?? ""} - ${view?.supplier_name ?? ""}`} size="xl"
        footer={view && (
          <div className="flex w-full flex-wrap justify-end gap-2">
            {view.status === "draft" && <button className="btn-secondary" onClick={() => { setViewId(null); setEditor({ po: view }); }}><Pencil size={14} /> Edit</button>}
            {(view.status === "draft" || (isManager && ["approved", "sent"].includes(view.status) && view.receipts.every((r) => r.status !== "received"))) && (
              <button className="btn-secondary text-red-600" onClick={() => setCancelling(view)}><Ban size={14} /> Cancel PO</button>
            )}
            {view.status === "partially_received" && isManager && <button className="btn-secondary" onClick={() => setClosing(view)}><Lock size={14} /> Close short</button>}
            {view.status !== "draft" && view.status !== "cancelled" && <button className="btn-secondary" onClick={() => printPo(view)}><Printer size={14} /> Print / PDF</button>}
            {view.status === "approved" && <button className="btn-secondary" onClick={() => markSent(view)}><Send size={14} /> Mark as sent</button>}
            {view.status === "draft" && isManager && <button className="btn-primary" onClick={() => approve(view)}><CheckCircle2 size={14} /> Approve</button>}
            {RECEIVABLE.includes(view.status) && <button className="btn-primary" onClick={() => setReceiving(view)}><PackageCheck size={14} /> Receive goods</button>}
          </div>
        )}>
        {view && <PODetail po={view} />}
      </Modal>

      <ReceiveGoods
        po={receiving}
        onClose={() => setReceiving(null)}
        onSaved={(grn) => {
          setReceiving(null);
          reload();
          reloadItems();
          const exceptions = grn.items.filter((l) => l.flags.length).length;
          toast(`${grn.purchase_no} saved - stock added to store${exceptions ? ` · ${exceptions} line(s) flagged` : ""}`);
        }}
      />

      <PromptDialog
        open={!!cancelling}
        title={`Cancel ${cancelling?.po_no ?? ""}`}
        message="Nothing has been received on this PO. Cancelling it removes it from the open orders."
        requireText danger confirmText="Cancel PO"
        onClose={() => setCancelling(null)}
        onConfirm={async (reason) => {
          try {
            await api.post(`/inventory/purchase-orders/${cancelling!.id}/cancel`, { reason });
            toast("Purchase order cancelled");
            setCancelling(null);
            reload();
          } catch (e) { toast((e as Error).message, "error"); }
        }}
      />

      <PromptDialog
        open={!!closing}
        title={`Close ${closing?.po_no ?? ""} short`}
        message="The remaining quantity will no longer be expected from the supplier. Goods already received stay in stock."
        requireText confirmText="Close PO"
        onClose={() => setClosing(null)}
        onConfirm={async (reason) => {
          try {
            await api.post(`/inventory/purchase-orders/${closing!.id}/close`, { reason });
            toast("Purchase order closed");
            setClosing(null);
            reload();
          } catch (e) { toast((e as Error).message, "error"); }
        }}
      />
    </div>
  );
}

function PODetail({ po }: { po: PurchaseOrder }) {
  return (
    <div className="space-y-3 text-sm">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div><span className="label">Order date</span>{dateOnly(po.order_date)}</div>
        <div><span className="label">Expected</span>{po.expected_date ? dateOnly(po.expected_date) : "-"}</div>
        <div><span className="label">Status</span><StatusBadge status={po.status} /></div>
        <div><span className="label">Source</span>{po.source}</div>
        <div><span className="label">Raised by</span>{po.created_by_name ?? "-"}</div>
        <div><span className="label">Approved by</span>{po.approved_by_name ? `${po.approved_by_name} · ${dateTime(po.approved_at)}` : "-"}</div>
        <div><span className="label">Sent</span>{po.sent_at ? dateTime(po.sent_at) : "-"}</div>
        <div><span className="label">Received value</span>{money(po.received_value)}</div>
      </div>
      <div className="overflow-x-auto">
        <table className="table-base">
          <thead><tr><th>Item</th><th className="text-right">Ordered</th><th className="text-right">Received</th><th className="text-right">Rejected</th><th className="text-right">Remaining</th><th className="text-right">Unit cost</th><th className="text-right">Amount</th></tr></thead>
          <tbody>
            {po.items.map((l) => (
              <tr key={l.id}>
                <td>{l.item_name}</td>
                <td className="text-right">{qty(l.quantity)} {l.unit_name}</td>
                <td className="text-right">{qty(l.received_qty)}</td>
                <td className={`text-right ${l.rejected_qty ? "text-red-600" : ""}`}>{qty(l.rejected_qty)}</td>
                <td className={`text-right ${l.remaining_qty && ["closed", "received"].includes(po.status) ? "text-amber-700" : ""}`}>{qty(l.remaining_qty)}</td>
                <td className="text-right">{money(l.unit_cost)}</td>
                <td className="text-right">{money(l.line_total)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="text-right">Ordered value <b>{money(po.total)}</b></div>
      {po.receipts.length > 0 && (
        <div>
          <div className="label">Goods received against this PO</div>
          <table className="table-base">
            <thead><tr><th>GRN #</th><th>Date</th><th>Invoice</th><th className="text-right">Total</th><th>Status</th><th /></tr></thead>
            <tbody>
              {po.receipts.map((r) => (
                <tr key={r.id}>
                  <td className="font-medium">{r.purchase_no}</td>
                  <td>{dateOnly(r.purchase_date)}</td>
                  <td>{r.invoice_no || "-"}</td>
                  <td className="text-right">{money(r.total)}</td>
                  <td><StatusBadge status={r.status} /></td>
                  <td>{r.has_exceptions && r.status === "received" && <Badge color="red">EXCEPTIONS</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-xs text-slate-500">Open Purchases (GRN) to see the details of each delivery, including short and rejected lines.</p>
        </div>
      )}
      {po.notes && <p className="whitespace-pre-wrap text-slate-600">{po.notes}</p>}
    </div>
  );
}

function POEditor({ state, suppliers, items, onClose, onSaved }: {
  state: EditorState | null; suppliers: Supplier[]; items: InventoryItem[]; onClose: () => void; onSaved: (po: PurchaseOrder) => void;
}) {
  const toast = useToast();
  const [supplierId, setSupplierId] = useState<number | "">("");
  const [orderDate, setOrderDate] = useState(isoDate());
  const [expected, setExpected] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<EditableLine[]>([]);
  const [busy, setBusy] = useState(false);
  const po = state?.po;

  useEffect(() => {
    if (!state) return;
    if (state.po) {
      setSupplierId(state.po.supplier_id);
      setOrderDate(state.po.order_date);
      setExpected(state.po.expected_date ?? "");
      setNotes(state.po.notes);
      setLines(state.po.items.map((l) => ({ item_id: l.item_id, quantity: String(l.quantity), unit_cost: String(l.unit_cost) })));
    } else {
      setSupplierId(state.supplierId ?? "");
      setOrderDate(isoDate());
      setExpected("");
      setNotes(state.source === "reorder" ? "Raised from the reorder list" : "");
      setLines(state.lines?.length ? state.lines : [{ item_id: "", quantity: "", unit_cost: "" }]);
    }
  }, [state]);

  const save = async () => {
    const payload = validLines(lines, true);
    if (!supplierId) return toast("Select a supplier", "error");
    if (!payload.length) return toast("Add at least one line with quantity", "error");
    const body = { supplier_id: supplierId, order_date: orderDate, expected_date: expected || null, notes, source: po?.source ?? state?.source ?? "manual", items: payload };
    setBusy(true);
    try {
      const saved = po
        ? await api.put<PurchaseOrder>(`/inventory/purchase-orders/${po.id}`, body)
        : await api.post<PurchaseOrder>("/inventory/purchase-orders", body);
      toast(`${saved.po_no} saved as draft`);
      onSaved(saved);
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={!!state} onClose={onClose} title={po ? `Edit ${po.po_no}` : "New purchase order"} size="xl"
      footer={<><button className="btn-secondary" onClick={onClose}>Cancel</button><button className="btn-primary" disabled={busy} onClick={save}>Save draft</button></>}>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Field label="Supplier">
          <select className="input" value={supplierId} onChange={(e) => setSupplierId(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Select…</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        <Field label="Order date"><input className="input" type="date" value={orderDate} onChange={(e) => setOrderDate(e.target.value)} /></Field>
        <Field label="Expected delivery"><input className="input" type="date" value={expected} onChange={(e) => setExpected(e.target.value)} /></Field>
      </div>
      <LineEditor items={items} lines={lines} onChange={setLines} withCost />
      <Field label="Notes" className="mt-3"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      <p className="mt-2 text-xs text-slate-500">A PO is saved as a draft. A manager approves it, then it can be printed for the supplier and goods received against it. Stock changes only when goods are received.</p>
    </Modal>
  );
}

function ReorderPicker({ open, suppliers, onClose, onPick }: {
  open: boolean; suppliers: Supplier[]; onClose: () => void; onPick: (supplierId: number | "", lines: EditableLine[]) => void;
}) {
  // fetched each time the dialog opens (the path switches between null and the endpoint)
  const { data, error } = useApi<ReorderSuggestion[]>(open ? "/inventory/purchase-orders/reorder-suggestions" : null);
  const [supplierId, setSupplierId] = useState<number | "">("");
  const [picked, setPicked] = useState<Record<number, string>>({}); // item_id -> qty

  useEffect(() => {
    if (!data) return;
    // default supplier: the one most of these items were last bought from
    const counts = new Map<number, number>();
    data.forEach((s) => s.last_supplier_id && counts.set(s.last_supplier_id, (counts.get(s.last_supplier_id) ?? 0) + 1));
    const top = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
    setSupplierId(top && suppliers.some((s) => s.id === top) ? top : "");
  }, [data, suppliers]);

  useEffect(() => {
    if (!data) return;
    const next: Record<number, string> = {};
    data.forEach((s) => {
      if (s.suggested_qty > 0 && (!supplierId || !s.last_supplier_id || s.last_supplier_id === supplierId)) next[s.item_id] = String(s.suggested_qty);
    });
    setPicked(next);
  }, [data, supplierId]);

  const chosen = (data ?? []).filter((s) => picked[s.item_id] !== undefined);

  return (
    <Modal open={open} onClose={onClose} title="Raise a PO from the reorder list" size="xl"
      footer={<><button className="btn-secondary" onClick={onClose}>Cancel</button>
        <button className="btn-primary" disabled={!chosen.length} onClick={() => onPick(supplierId, chosen.map((s) => ({ item_id: s.item_id, quantity: picked[s.item_id], unit_cost: String(s.last_purchase_price || "") })))}>
          Continue with {chosen.length} item{chosen.length === 1 ? "" : "s"}
        </button></>}>
      <ErrorBox message={error} />
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <Field label="Supplier">
          <select className="input w-64" value={supplierId} onChange={(e) => setSupplierId(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Any supplier</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        <p className="pb-2 text-xs text-slate-500">Suggested quantity brings store stock up to twice the reorder level, minus what is already on open POs.</p>
      </div>
      {!data ? <Spinner /> : data.length === 0 ? <Empty message="No items are at or below their reorder level." /> : (
        <div className="overflow-x-auto">
          <table className="table-base">
            <thead><tr><th /><th>Item</th><th className="text-right">In store</th><th className="text-right">Reorder level</th><th className="text-right">On order</th><th>Order qty</th><th>Last supplier</th><th className="text-right">Last price</th></tr></thead>
            <tbody>
              {data.map((s) => {
                const on = picked[s.item_id] !== undefined;
                return (
                  <tr key={s.item_id} className={on ? "" : "text-slate-400"}>
                    <td><input type="checkbox" checked={on} aria-label={`Order ${s.item_name}`} onChange={(e) => setPicked((p) => {
                      const n = { ...p };
                      if (e.target.checked) n[s.item_id] = String(s.suggested_qty || s.reorder_level);
                      else delete n[s.item_id];
                      return n;
                    })} /></td>
                    <td>{s.item_name}</td>
                    <td className="text-right">{qty(s.store_qty)} {s.unit_name}</td>
                    <td className="text-right">{qty(s.reorder_level)}</td>
                    <td className="text-right">{s.on_order ? qty(s.on_order) : "-"}</td>
                    <td><input className="input w-24" type="number" min="0" step="0.001" disabled={!on} value={picked[s.item_id] ?? ""} aria-label="Order quantity"
                      onChange={(e) => setPicked((p) => ({ ...p, [s.item_id]: e.target.value }))} /></td>
                    <td>{s.last_supplier_name ?? "-"}</td>
                    <td className="text-right">{money(s.last_purchase_price)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}

interface ReceiveRow { accepted: string; rejected: string; reason: string; cost: string }

function ReceiveGoods({ po, onClose, onSaved }: { po: PurchaseOrder | null; onClose: () => void; onSaved: (grn: Purchase) => void }) {
  const toast = useToast();
  const [date, setDate] = useState(isoDate());
  const [invoice, setInvoice] = useState("");
  const [paid, setPaid] = useState("0");
  const [notes, setNotes] = useState("");
  const [rows, setRows] = useState<Record<number, ReceiveRow>>({});
  const [busy, setBusy] = useState(false);
  const open = (po?.items ?? []).filter((l) => l.remaining_qty > 0);

  useEffect(() => {
    if (!po) return;
    setDate(isoDate());
    setInvoice("");
    setPaid("0");
    setNotes("");
    setRows(Object.fromEntries(po.items.filter((l) => l.remaining_qty > 0).map((l) => [l.id, { accepted: String(l.remaining_qty), rejected: "", reason: "", cost: String(l.unit_cost) }])));
  }, [po]);

  const set = (id: number, patch: Partial<ReceiveRow>) => setRows((r) => ({ ...r, [id]: { ...r[id], ...patch } }));
  const total = open.reduce((s, l) => s + (parseFloat(rows[l.id]?.accepted) || 0) * (parseFloat(rows[l.id]?.cost) || 0), 0);

  const save = async () => {
    if (!po) return;
    const items = open
      .map((l) => ({ l, r: rows[l.id] }))
      .filter(({ r }) => r && ((parseFloat(r.accepted) || 0) > 0 || (parseFloat(r.rejected) || 0) > 0))
      .map(({ l, r }) => ({
        po_item_id: l.id,
        accepted_qty: parseFloat(r.accepted) || 0,
        rejected_qty: parseFloat(r.rejected) || 0,
        reject_reason: r.reason,
        unit_cost: r.cost === "" ? null : parseFloat(r.cost) || 0,
      }));
    if (!items.length) return toast("Enter what arrived on at least one line", "error");
    if (items.some((i) => i.rejected_qty > 0 && !i.reject_reason.trim())) return toast("Give a reason for rejected quantities", "error");
    setBusy(true);
    try {
      const grn = await api.post<Purchase>(`/inventory/purchase-orders/${po.id}/receive`, { received_date: date, invoice_no: invoice, notes, paid_amount: parseFloat(paid) || 0, items });
      onSaved(grn);
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={!!po} onClose={onClose} title={`Receive goods - ${po?.po_no ?? ""} (${po?.supplier_name ?? ""})`} size="xl"
      footer={<><button className="btn-secondary" onClick={onClose}>Cancel</button><button className="btn-primary" disabled={busy} onClick={save}>Save & receive stock</button></>}>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        <Field label="Received on"><input className="input" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
        <Field label="Supplier invoice #"><input className="input" value={invoice} onChange={(e) => setInvoice(e.target.value)} /></Field>
        <Field label="Amount paid now"><input className="input" type="number" min={0} value={paid} onChange={(e) => setPaid(e.target.value)} /></Field>
        <Field label="Notes"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      </div>
      <div className="overflow-x-auto rounded-lg border border-slate-200">
        <table className="table-base">
          <thead><tr><th>Item</th><th className="text-right">Still to come</th><th>Accepted</th><th>Rejected</th><th>Reject reason</th><th>Unit cost</th><th className="text-right">Amount</th></tr></thead>
          <tbody>
            {open.map((l) => {
              const r = rows[l.id] ?? { accepted: "", rejected: "", reason: "", cost: "" };
              const acc = parseFloat(r.accepted) || 0;
              const rej = parseFloat(r.rejected) || 0;
              const over = acc > l.remaining_qty;
              const short = !over && acc + rej < l.remaining_qty;
              const priceDiff = r.cost !== "" && (parseFloat(r.cost) || 0) !== l.unit_cost;
              return (
                <tr key={l.id}>
                  <td>
                    {l.item_name}
                    <div className="flex flex-wrap gap-1 pt-1">
                      {over && <Badge color="red">MORE THAN ORDERED</Badge>}
                      {short && <Badge color="yellow">{FLAG_LABEL.short.toUpperCase()}</Badge>}
                      {rej > 0 && <Badge color="red">{FLAG_LABEL.rejected.toUpperCase()}</Badge>}
                      {priceDiff && <Badge color="purple">PO PRICE {money(l.unit_cost)}</Badge>}
                    </div>
                  </td>
                  <td className="whitespace-nowrap text-right">{qty(l.remaining_qty)} {l.unit_name}</td>
                  <td><input className={`input w-24 ${over ? "border-red-400" : ""}`} type="number" min="0" step="0.001" value={r.accepted} aria-label="Accepted quantity" onChange={(e) => set(l.id, { accepted: e.target.value })} /></td>
                  <td><input className="input w-24" type="number" min="0" step="0.001" value={r.rejected} aria-label="Rejected quantity" onChange={(e) => set(l.id, { rejected: e.target.value })} /></td>
                  <td><input className="input w-40" value={r.reason} placeholder={rej > 0 ? "Damaged, expired…" : ""} aria-label="Reject reason" onChange={(e) => set(l.id, { reason: e.target.value })} /></td>
                  <td><input className="input w-28" type="number" min="0" step="0.01" value={r.cost} aria-label="Unit cost" onChange={(e) => set(l.id, { cost: e.target.value })} /></td>
                  <td className="whitespace-nowrap text-right">{money(acc * (parseFloat(r.cost) || 0))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm">
        <p className="text-xs text-slate-500">Only accepted quantities go into store stock. Short and rejected quantities are flagged on the GRN; the rest stays open on the PO.</p>
        <div>Total <b>{money(total)}</b></div>
      </div>
    </Modal>
  );
}
