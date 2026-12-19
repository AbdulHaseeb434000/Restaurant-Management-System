"use client";

import clsx from "clsx";
import { ArrowDownToLine, ArrowUpFromLine, CheckCircle2, Eye, Landmark, Lock, PlayCircle, Printer, Wallet } from "lucide-react";
import { useMemo, useState } from "react";
import { usePrint } from "@/components/PrintProvider";
import { AsyncButton, Badge, Empty, ErrorBox, Field, Modal, PageHeader, Spinner, StatCard, StatusBadge, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dateTime, daysAgo, isoDate, money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { DENOMINATIONS, MOVEMENT_LABEL } from "@/lib/shifts";
import type { CashShift } from "@/lib/types";

type MoveType = "pay_in" | "pay_out" | "drop";

function Variance({ value }: { value: number | null }) {
  if (value == null) return <span className="text-slate-400">-</span>;
  if (value === 0) return <span className="text-emerald-700">0.00</span>;
  return (
    <span className={value < 0 ? "font-semibold text-red-600" : "font-semibold text-amber-700"}>
      {value > 0 ? "+" : ""}
      {money(value, false)} {value < 0 ? "short" : "over"}
    </span>
  );
}

export default function ShiftsPage() {
  const print = usePrint();
  const { can, user } = useAuth();
  const isManager = can("shifts.manage");
  const current = useApi<CashShift | null>("/shifts/current");
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState(daysAgo(14));
  const [dateTo, setDateTo] = useState(isoDate());
  const list = useApi<CashShift[]>("/shifts", { status: status || undefined, date_from: dateFrom, date_to: dateTo });
  const [viewId, setViewId] = useState<number | null>(null);
  const view = useMemo(() => (list.data ?? []).find((s) => s.id === viewId) ?? null, [list.data, viewId]);

  const reloadAll = async () => {
    await Promise.all([current.reload(), list.reload()]);
  };

  return (
    <div>
      <PageHeader
        title="Cash Shifts"
        subtitle={isManager ? "Open and close tills, count cash and review every cashier's shift" : "Open your till, record cash in and out, and count the drawer at the end"}
      />
      <ErrorBox message={current.error || list.error} />

      {current.loading && current.data === null ? (
        <Spinner />
      ) : current.data ? (
        <CurrentShift shift={current.data} onChange={reloadAll} />
      ) : (
        <OpenShift onOpened={reloadAll} />
      )}

      <div className="mb-3 mt-8 flex flex-wrap items-end justify-between gap-3">
        <h2 className="text-lg font-semibold">{isManager ? "All shifts" : "My shifts"}</h2>
        <div className="card flex flex-wrap gap-3 p-3">
          <Field label="From"><input type="date" className="input" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></Field>
          <Field label="To"><input type="date" className="input" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></Field>
          <Field label="Status">
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All</option>
              <option value="open">Open</option>
              <option value="closed">Closed (to review)</option>
              <option value="reviewed">Reviewed</option>
            </select>
          </Field>
        </div>
      </div>
      <div className="card overflow-x-auto">
        {!list.data ? (
          <Spinner />
        ) : list.data.length === 0 ? (
          <Empty message="No shifts in this period." />
        ) : (
          <table className="table-base">
            <thead>
              <tr>
                <th>Shift</th><th>Cashier</th><th>Opened</th><th>Closed</th><th className="text-right">Float</th>
                <th className="text-right">Expected</th><th className="text-right">Counted</th><th className="text-right">Over / short</th><th>Status</th><th />
              </tr>
            </thead>
            <tbody>
              {list.data.map((s) => (
                <tr key={s.id}>
                  <td className="font-medium">{s.shift_no}</td>
                  <td>{s.user_name}{s.user_id === user?.id && <span className="ml-1 text-xs text-slate-400">(you)</span>}</td>
                  <td className="whitespace-nowrap">{dateTime(s.opened_at)}</td>
                  <td className="whitespace-nowrap">{dateTime(s.closed_at)}</td>
                  <td className="text-right">{money(s.opening_float)}</td>
                  <td className="text-right">{s.expected_cash == null ? <span className="text-slate-400">hidden</span> : money(s.expected_cash)}</td>
                  <td className="text-right">{s.counted_cash == null ? "-" : money(s.counted_cash)}</td>
                  <td className="text-right">
                    <Variance value={s.variance} />
                    {s.over_tolerance && <span className="ml-1"><Badge color="red">CHECK</Badge></span>}
                  </td>
                  <td><StatusBadge status={s.status} /></td>
                  <td className="whitespace-nowrap text-right">
                    <button className="btn-ghost btn-sm" onClick={() => setViewId(s.id)} title="View"><Eye size={16} /></button>
                    <button className="btn-ghost btn-sm" onClick={() => print.shift(s.id)} title="Print report"><Printer size={16} /></button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {view && <ShiftDetail shift={view} canReview={isManager && view.status === "closed" && (view.user_id !== user?.id || user?.role === "admin")} onClose={() => setViewId(null)} onChange={reloadAll} />}
    </div>
  );
}

// --------------------------------------------------------------------------- open

function OpenShift({ onOpened }: { onOpened: () => Promise<void> }) {
  const toast = useToast();
  const { settings } = useAuth();
  const [float, setFloat] = useState("");
  const [notes, setNotes] = useState("");
  const open = async () => {
    try {
      await api.post("/shifts/open", { opening_float: Number(float) || 0, notes });
      toast("Shift opened");
      setFloat("");
      setNotes("");
      await onOpened();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  return (
    <div className="card max-w-2xl p-5">
      <div className="mb-1 flex items-center gap-2 font-semibold"><PlayCircle size={18} className="text-brand-600" /> You have no open shift</div>
      <p className="mb-4 text-sm text-slate-500">
        Count the cash float in the drawer and open your shift. Every payment you take is then counted in this shift.
        {settings?.require_open_shift ? " Payments cannot be taken without an open shift." : ""}
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Opening float (cash in drawer)">
          <input className="input" type="number" min={0} step="0.01" value={float} onChange={(e) => setFloat(e.target.value)} placeholder="0.00" />
        </Field>
        <Field label="Note (optional)"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. Drawer 1" /></Field>
      </div>
      <AsyncButton className="btn-primary mt-4" onClick={open}><PlayCircle size={16} /> Open shift</AsyncButton>
    </div>
  );
}

// --------------------------------------------------------------------------- current shift

function CurrentShift({ shift, onChange }: { shift: CashShift; onChange: () => Promise<void> }) {
  const print = usePrint();
  const [moving, setMoving] = useState<MoveType | null>(null);
  const [closing, setClosing] = useState(false);
  const [result, setResult] = useState<CashShift | null>(null);
  const hidden = shift.expected_hidden;
  return (
    <div className="card p-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div>
          <div className="flex items-center gap-2 text-lg font-semibold">{shift.shift_no} <StatusBadge status={shift.status} /></div>
          <div className="text-sm text-slate-500">Opened {dateTime(shift.opened_at)}{shift.opening_notes ? ` · ${shift.opening_notes}` : ""}</div>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <button className="btn-secondary" onClick={() => setMoving("pay_in")}><ArrowDownToLine size={16} /> Pay in</button>
          <button className="btn-secondary" onClick={() => setMoving("pay_out")}><ArrowUpFromLine size={16} /> Pay out</button>
          <button className="btn-secondary" onClick={() => setMoving("drop")}><Landmark size={16} /> Drop to safe</button>
          <button className="btn-secondary" onClick={() => print.shift(shift.id)}><Printer size={16} /> X report</button>
          <button className="btn-primary" onClick={() => setClosing(true)}><Lock size={16} /> Close shift</button>
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Opening float" value={money(shift.opening_float)} icon={<Wallet size={18} />} tone="slate" />
        <StatCard label="Cash sales" value={hidden ? "Hidden" : money(shift.cash_sales)} sub={`${shift.payment_count} payments · ${shift.order_count} orders`} tone="green" />
        <StatCard label="Card + online" value={money(shift.card_sales + shift.online_sales)} sub={`Card ${money(shift.card_sales, false)} · Online ${money(shift.online_sales, false)}`} tone="blue" />
        <StatCard label="Cash in / out" value={money(shift.pay_ins - shift.pay_outs - shift.drops - shift.cash_refunds)} sub={`In ${money(shift.pay_ins, false)} · Out ${money(shift.pay_outs + shift.drops + shift.cash_refunds, false)}`} tone="slate" />
        <StatCard label="Expected in drawer" value={hidden ? "Hidden" : money(shift.expected_cash)} sub={hidden ? "Blind close: count the drawer to see the result" : undefined} tone="brand" />
      </div>
      {shift.movements.length > 0 && <MovementsTable shift={shift} />}

      {moving && <MovementModal shift={shift} type={moving} onClose={() => setMoving(null)} onDone={onChange} />}
      {closing && (
        <CloseModal
          shift={shift}
          onClose={() => setClosing(false)}
          onClosed={async (s) => {
            setClosing(false);
            setResult(s);
            await onChange();
          }}
        />
      )}
      {result && <CloseResult shift={result} onClose={() => setResult(null)} />}
    </div>
  );
}

function MovementsTable({ shift }: { shift: CashShift }) {
  return (
    <div className="mt-4 overflow-x-auto">
      <table className="table-base">
        <thead><tr><th>Time</th><th>Type</th><th>Reason</th><th>By</th><th className="text-right">Amount</th></tr></thead>
        <tbody>
          {shift.movements.map((m) => (
            <tr key={m.id}>
              <td className="whitespace-nowrap">{dateTime(m.created_at)}</td>
              <td>{MOVEMENT_LABEL[m.movement_type]}{m.expense_id ? <span className="ml-1 text-xs text-slate-400">(expense)</span> : null}</td>
              <td>{m.reason}</td>
              <td>{m.created_by_name ?? "-"}</td>
              <td className={clsx("text-right", m.movement_type === "pay_in" ? "text-emerald-700" : "text-red-600")}>
                {m.movement_type === "pay_in" ? "+" : "-"}{money(m.amount, false)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MovementModal({ shift, type, onClose, onDone }: { shift: CashShift; type: MoveType; onClose: () => void; onDone: () => Promise<void> }) {
  const toast = useToast();
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [asExpense, setAsExpense] = useState(false);
  const [categoryId, setCategoryId] = useState("");
  const { data: categories } = useApi<{ id: number; name: string }[]>(type === "pay_out" ? "/expenses/categories" : null);
  const help = {
    pay_in: "Cash added to the drawer, e.g. extra change from the safe.",
    pay_out: "Cash paid from the drawer, e.g. a small purchase or a rider's fuel.",
    drop: "Cash taken out of the drawer and put in the safe or sent to the bank.",
  }[type];
  const save = async () => {
    try {
      await api.post(`/shifts/${shift.id}/movements`, {
        movement_type: type,
        amount: Number(amount),
        reason,
        expense_category_id: type === "pay_out" && asExpense && categoryId ? Number(categoryId) : null,
      });
      toast(`${MOVEMENT_LABEL[type]} recorded`);
      onClose();
      await onDone();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  return (
    <Modal
      open
      title={`${MOVEMENT_LABEL[type]} · ${shift.shift_no}`}
      onClose={onClose}
      size="sm"
      footer={
        <>
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <AsyncButton onClick={save} disabled={!(Number(amount) > 0) || !reason.trim() || (asExpense && !categoryId)}>Save</AsyncButton>
        </>
      }
    >
      <p className="mb-3 text-sm text-slate-500">{help}</p>
      <div className="space-y-3">
        <Field label="Amount"><input className="input" type="number" min={0} step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} autoFocus /></Field>
        <Field label="Reason"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={255} /></Field>
        {type === "pay_out" && (
          <div className="rounded-lg bg-slate-50 p-3">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={asExpense} onChange={(e) => setAsExpense(e.target.checked)} />
              Also record it as a cash expense
            </label>
            {asExpense && (
              <select className="input mt-2" value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
                <option value="">Choose expense category</option>
                {(categories ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}

function CloseModal({ shift, onClose, onClosed }: { shift: CashShift; onClose: () => void; onClosed: (s: CashShift) => Promise<void> }) {
  const toast = useToast();
  const { settings } = useAuth();
  const [counts, setCounts] = useState<Record<number, string>>({});
  const [manual, setManual] = useState("");
  const [notes, setNotes] = useState("");
  const denomTotal = DENOMINATIONS.reduce((sum, d) => sum + d * (parseInt(counts[d] || "0", 10) || 0), 0);
  const usingDenoms = denomTotal > 0;
  const counted = usingDenoms ? denomTotal : Number(manual);
  const close = async () => {
    try {
      const denominations = DENOMINATIONS.map((d) => ({ value: d, count: parseInt(counts[d] || "0", 10) || 0 })).filter((d) => d.count > 0);
      const s = await api.post<CashShift>(`/shifts/${shift.id}/close`, {
        counted_cash: usingDenoms ? null : Number(manual) || 0,
        denominations,
        notes,
      });
      toast(`${shift.shift_no} closed`);
      await onClosed(s);
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  return (
    <Modal
      open
      title={`Close ${shift.shift_no}`}
      onClose={onClose}
      size="md"
      footer={
        <>
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <AsyncButton onClick={close} disabled={!usingDenoms && manual === ""}><Lock size={16} /> Close shift</AsyncButton>
        </>
      }
    >
      <p className="mb-3 text-sm text-slate-500">
        Count all the cash in the drawer, including the float. Enter how many of each note and coin, or type the total.
        {shift.expected_hidden ? " You will see the result after closing." : ` Expected: ${money(shift.expected_cash)}.`}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {DENOMINATIONS.map((d) => (
          <Field key={d} label={money(d, false).replace(".00", "")}>
            <input
              className="input"
              inputMode="numeric"
              value={counts[d] ?? ""}
              onChange={(e) => setCounts({ ...counts, [d]: e.target.value.replace(/\D/g, "") })}
              placeholder="0"
            />
          </Field>
        ))}
      </div>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <Field label={usingDenoms ? "Counted total (from notes and coins)" : "Counted total"}>
          {usingDenoms ? (
            <div className="input bg-slate-50 font-semibold">{money(denomTotal)}</div>
          ) : (
            <input className="input" type="number" min={0} step="0.01" value={manual} onChange={(e) => setManual(e.target.value)} />
          )}
        </Field>
        {!shift.expected_hidden && shift.expected_cash != null && (manual !== "" || usingDenoms) && (
          <Field label="Over / short">
            <div className="input bg-slate-50"><Variance value={Math.round((counted - shift.expected_cash) * 100) / 100} /></div>
          </Field>
        )}
      </div>
      <Field label={`Closing note${Number(settings?.shift_variance_tolerance) > 0 ? ` (needed if over or short by more than ${money(settings?.shift_variance_tolerance)})` : " (needed if the count is over or short)"}`} className="mt-4">
        <textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </Field>
    </Modal>
  );
}

function CloseResult({ shift, onClose }: { shift: CashShift; onClose: () => void }) {
  const print = usePrint();
  return (
    <Modal
      open
      title={`${shift.shift_no} closed`}
      onClose={onClose}
      size="sm"
      footer={
        <>
          <button className="btn-secondary" onClick={() => print.shift(shift.id)}><Printer size={16} /> Print Z report</button>
          <button className="btn-primary" onClick={onClose}>Done</button>
        </>
      }
    >
      <div className="space-y-2 text-sm">
        <Row label="Expected cash" value={money(shift.expected_cash)} />
        <Row label="Counted cash" value={money(shift.counted_cash)} />
        <Row label="Over / short" value={<Variance value={shift.variance} />} />
      </div>
      {shift.over_tolerance && <p className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-700">The difference is outside the allowed amount. A manager will review this shift.</p>}
    </Modal>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between border-b border-slate-100 pb-1">
      <span className="text-slate-500">{label}</span>
      <span className="font-medium">{value}</span>
    </div>
  );
}

// --------------------------------------------------------------------------- detail / review

function ShiftDetail({ shift, canReview, onClose, onChange }: { shift: CashShift; canReview: boolean; onClose: () => void; onChange: () => Promise<void> }) {
  const print = usePrint();
  const toast = useToast();
  const [notes, setNotes] = useState("");
  const review = async () => {
    try {
      await api.post(`/shifts/${shift.id}/review`, { notes });
      toast(`${shift.shift_no} reviewed`);
      await onChange();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  const hidden = shift.expected_hidden;
  return (
    <Modal
      open
      title={`${shift.shift_no} · ${shift.user_name}`}
      onClose={onClose}
      size="lg"
      footer={
        <>
          <button className="btn-secondary" onClick={() => print.shift(shift.id)}><Printer size={16} /> Print</button>
          {canReview && <AsyncButton onClick={review} disabled={shift.over_tolerance && !notes.trim()}><CheckCircle2 size={16} /> Mark reviewed</AsyncButton>}
        </>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-slate-500">
        <StatusBadge status={shift.status} />
        <span>Opened {dateTime(shift.opened_at)}</span>
        {shift.closed_at && <span>· Closed {dateTime(shift.closed_at)}{shift.closed_by_name && shift.closed_by_name !== shift.user_name ? ` by ${shift.closed_by_name}` : ""}</span>}
      </div>
      <div className="grid gap-x-8 gap-y-1 text-sm sm:grid-cols-2">
        <Row label="Opening float" value={money(shift.opening_float)} />
        <Row label="Cash sales" value={hidden ? "Hidden" : money(shift.cash_sales)} />
        <Row label="Card sales" value={money(shift.card_sales)} />
        <Row label="Online sales" value={money(shift.online_sales)} />
        <Row label="Pay-ins" value={money(shift.pay_ins)} />
        <Row label="Pay-outs" value={money(shift.pay_outs)} />
        <Row label="Drops to safe" value={money(shift.drops)} />
        <Row label="Cash refunds" value={money(shift.cash_refunds)} />
        <Row label="Expected cash" value={hidden ? "Hidden" : money(shift.expected_cash)} />
        <Row label="Counted cash" value={shift.counted_cash == null ? "-" : money(shift.counted_cash)} />
        <Row label="Over / short" value={<Variance value={shift.variance} />} />
        <Row label="Payments / orders" value={`${shift.payment_count} / ${shift.order_count}`} />
        <Row label="Discounts given" value={money(shift.discount_total)} />
        <Row label={`Voided items (${shift.void_count})`} value={money(shift.void_value)} />
      </div>
      {shift.over_tolerance && <p className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-700">The count was outside the allowed difference.</p>}
      {(shift.opening_notes || shift.closing_notes || shift.review_notes) && (
        <div className="mt-3 space-y-1 text-sm">
          {shift.opening_notes && <div><b>Opening note:</b> {shift.opening_notes}</div>}
          {shift.closing_notes && <div><b>Closing note:</b> {shift.closing_notes}</div>}
          {shift.review_notes && <div><b>Review note:</b> {shift.review_notes}</div>}
          {shift.reviewed_by_name && <div className="text-slate-500">Reviewed by {shift.reviewed_by_name} on {dateTime(shift.reviewed_at)}</div>}
        </div>
      )}
      {shift.movements.length > 0 ? <MovementsTable shift={shift} /> : <p className="mt-3 text-sm text-slate-400">No cash in or out during this shift.</p>}
      {canReview && (
        <Field label={shift.over_tolerance ? "Review note (needed)" : "Review note (optional)"} className="mt-4">
          <textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
      )}
    </Modal>
  );
}
