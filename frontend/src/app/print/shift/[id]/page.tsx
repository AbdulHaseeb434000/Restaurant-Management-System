"use client";

import { useParams } from "next/navigation";
import { useEffect } from "react";
import { Spinner } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { dateTime, money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { MOVEMENT_LABEL } from "@/lib/shifts";
import type { CashShift } from "@/lib/types";

/** 80 mm shift report: X report while the shift is open, Z (closing) report once closed. */
export default function ShiftReportPage() {
  const { id } = useParams<{ id: string }>();
  const { settings, user, loading } = useAuth();
  const { data: s, error } = useApi<CashShift>(user ? `/shifts/${id}` : null);

  useEffect(() => {
    if (s && settings) {
      const t = setTimeout(() => window.print(), 400);
      return () => clearTimeout(t);
    }
  }, [s, settings]);

  if (!loading && !user) return <p className="p-6">Please sign in first.</p>;
  if (error) return <p className="p-6 text-red-600">{error}</p>;
  if (!s || !settings) return <Spinner />;

  const open = s.status === "open";
  return (
    <div className="mx-auto w-[300px] p-3 font-mono text-[12px] leading-snug text-black">
      <div className="text-center">
        <div className="text-base font-bold">{settings.restaurant_name}</div>
        <div className="my-2 border-t border-dashed border-black" />
        <div className="font-bold">{open ? "SHIFT X REPORT (OPEN)" : "SHIFT CLOSING (Z) REPORT"}</div>
      </div>
      <div className="mt-1">
        <div>Shift: {s.shift_no}</div>
        <div>Cashier: {s.user_name}</div>
        <div>Opened: {dateTime(s.opened_at)}</div>
        {s.closed_at && <div>Closed: {dateTime(s.closed_at)}{s.closed_by_name && s.closed_by_name !== s.user_name ? ` by ${s.closed_by_name}` : ""}</div>}
        {!open && <div>Status: {s.status.toUpperCase()}</div>}
      </div>

      <Rule />
      <div className="font-bold">Sales taken</div>
      <Line label="Cash" value={s.cash_sales == null ? "hidden" : money(s.cash_sales, false)} />
      <Line label="Card" value={money(s.card_sales, false)} />
      <Line label="Online" value={money(s.online_sales, false)} />
      <Line label="Total" value={s.total_sales == null ? "hidden" : money(s.total_sales, false)} bold />
      <Line label="Payments / orders" value={`${s.payment_count} / ${s.order_count}`} />
      <Line label="Discounts given" value={money(s.discount_total, false)} />
      <Line label={`Voided items (${s.void_count})`} value={money(s.void_value, false)} />

      <Rule />
      <div className="font-bold">Cash drawer</div>
      <Line label="Opening float" value={money(s.opening_float, false)} />
      <Line label="+ Cash sales" value={s.cash_sales == null ? "hidden" : money(s.cash_sales, false)} />
      <Line label="+ Pay-ins" value={money(s.pay_ins, false)} />
      <Line label="- Pay-outs" value={money(s.pay_outs, false)} />
      <Line label="- Drops to safe" value={money(s.drops, false)} />
      <Line label="- Cash refunds" value={money(s.cash_refunds, false)} />
      <div className="my-1 border-t border-black" />
      <Line label="Expected cash" value={s.expected_cash == null ? "hidden" : money(s.expected_cash, false)} bold />
      {s.counted_cash != null && <Line label="Counted cash" value={money(s.counted_cash, false)} bold />}
      {s.variance != null && (
        <Line label={s.variance > 0 ? "OVER" : s.variance < 0 ? "SHORT" : "Balanced"} value={money(s.variance, false)} bold />
      )}
      {s.over_tolerance && <div className="text-center font-bold">** OUTSIDE ALLOWED DIFFERENCE **</div>}

      {s.denominations.length > 0 && (
        <>
          <Rule />
          <div className="font-bold">Count</div>
          {s.denominations.map((d) => (
            <Line key={d.value} label={`${money(d.value, false)} x ${d.count}`} value={money(d.value * d.count, false)} />
          ))}
        </>
      )}

      {s.movements.length > 0 && (
        <>
          <Rule />
          <div className="font-bold">Cash in / out</div>
          {s.movements.map((m) => (
            <div key={m.id}>
              <Line label={`${MOVEMENT_LABEL[m.movement_type]} ${new Date(m.created_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`} value={money(m.amount, false)} />
              <div className="pl-2 text-[10px]">{m.reason}</div>
            </div>
          ))}
        </>
      )}

      {(s.opening_notes || s.closing_notes || s.review_notes) && <Rule />}
      {s.opening_notes && <div>Opening note: {s.opening_notes}</div>}
      {s.closing_notes && <div>Closing note: {s.closing_notes}</div>}
      {s.review_notes && <div>Review: {s.review_notes}</div>}
      {s.reviewed_by_name && <div>Reviewed by {s.reviewed_by_name}, {dateTime(s.reviewed_at)}</div>}

      <Rule />
      <div className="mt-6 flex justify-between">
        <span>Cashier ________</span>
        <span>Manager ________</span>
      </div>
      <div className="no-print mt-6 flex justify-center gap-2 font-sans">
        <button className="btn-primary" onClick={() => window.print()}>Print</button>
        <button className="btn-secondary" onClick={() => window.close()}>Close</button>
      </div>
    </div>
  );
}

function Rule() {
  return <div className="my-2 border-t border-dashed border-black" />;
}

function Line({ label, value, bold }: { label: string; value: string; bold?: boolean }) {
  return (
    <div className={`flex justify-between ${bold ? "font-bold" : ""}`}>
      <span>{label}</span>
      <span>{value}</span>
    </div>
  );
}
