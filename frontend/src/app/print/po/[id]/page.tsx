"use client";

import { useParams } from "next/navigation";
import { useEffect } from "react";
import { Spinner } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { dateOnly, dateTime, money, qty } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { PurchaseOrder } from "@/lib/types";

/** Printable purchase order (A4). Use the browser's "Save as PDF" to share it with the supplier. */
export default function PurchaseOrderPrintPage() {
  const { id } = useParams<{ id: string }>();
  const { settings, user, loading } = useAuth();
  const { data: po, error } = useApi<PurchaseOrder>(user ? `/inventory/purchase-orders/${id}` : null);

  useEffect(() => {
    if (po && settings) {
      const t = setTimeout(() => window.print(), 400);
      return () => clearTimeout(t);
    }
  }, [po, settings]);

  if (!loading && !user) return <p className="p-6">Please sign in first.</p>;
  if (error) return <p className="p-6 text-red-600">{error}</p>;
  if (!po || !settings) return <Spinner />;

  const notApproved = po.status === "draft" || po.status === "cancelled";
  return (
    <div className="mx-auto max-w-[760px] p-8 text-[13px] leading-snug text-black">
      <div className="flex items-start justify-between border-b-2 border-black pb-3">
        <div>
          <div className="text-xl font-bold">{settings.restaurant_name}</div>
          {settings.address && <div>{settings.address}</div>}
          {settings.phone && <div>Tel: {settings.phone}</div>}
        </div>
        <div className="text-right">
          <div className="text-2xl font-bold tracking-wide">PURCHASE ORDER</div>
          <div className="mt-1 text-base font-semibold">{po.po_no}</div>
          {notApproved && <div className="mt-1 font-bold text-red-700">{po.status === "draft" ? "DRAFT - NOT APPROVED" : "CANCELLED"}</div>}
        </div>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-6">
        <div>
          <div className="text-xs font-semibold uppercase text-slate-600">Supplier</div>
          <div className="font-semibold">{po.supplier_name}</div>
          {po.supplier_address && <div className="whitespace-pre-wrap">{po.supplier_address}</div>}
          {po.supplier_phone && <div>Tel: {po.supplier_phone}</div>}
        </div>
        <div className="text-right">
          <div>Order date: <b>{dateOnly(po.order_date)}</b></div>
          {po.expected_date && <div>Deliver by: <b>{dateOnly(po.expected_date)}</b></div>}
          {po.approved_by_name && <div>Approved by: {po.approved_by_name}</div>}
          {po.approved_at && <div className="text-xs text-slate-600">{dateTime(po.approved_at)}</div>}
        </div>
      </div>

      <table className="mt-5 w-full border-collapse">
        <thead>
          <tr className="border-y border-black text-left">
            <th className="py-1.5 pr-2">#</th>
            <th className="py-1.5 pr-2">Item</th>
            <th className="py-1.5 pr-2 text-right">Quantity</th>
            <th className="py-1.5 pr-2 text-right">Unit price</th>
            <th className="py-1.5 text-right">Amount</th>
          </tr>
        </thead>
        <tbody>
          {po.items.map((l, i) => (
            <tr key={l.id} className="border-b border-slate-300">
              <td className="py-1.5 pr-2">{i + 1}</td>
              <td className="py-1.5 pr-2">{l.item_name}</td>
              <td className="py-1.5 pr-2 text-right">{qty(l.quantity)} {l.unit_name}</td>
              <td className="py-1.5 pr-2 text-right">{money(l.unit_cost)}</td>
              <td className="py-1.5 text-right">{money(l.line_total)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={4} className="pt-2 text-right font-semibold">Total</td>
            <td className="pt-2 text-right text-base font-bold">{money(po.total)}</td>
          </tr>
        </tfoot>
      </table>

      {po.notes && (
        <div className="mt-4">
          <div className="text-xs font-semibold uppercase text-slate-600">Notes</div>
          <div className="whitespace-pre-wrap">{po.notes}</div>
        </div>
      )}

      <div className="mt-16 grid grid-cols-2 gap-10 text-center text-xs">
        <div className="border-t border-black pt-1">Authorised by</div>
        <div className="border-t border-black pt-1">Supplier acknowledgement</div>
      </div>
      <p className="mt-6 text-center text-[11px] text-slate-500">Please quote {po.po_no} on your delivery note and invoice.</p>
    </div>
  );
}
