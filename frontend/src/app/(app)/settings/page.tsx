"use client";

import clsx from "clsx";
import { BookOpenCheck, PackageMinus, Save } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { AsyncButton, Field, PageHeader, Spinner, Toggle, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AppSettings } from "@/lib/types";

export default function SettingsPage() {
  const toast = useToast();
  const { settings, refreshSettings } = useAuth();
  const [form, setForm] = useState<AppSettings | null>(null);
  const [pw, setPw] = useState({ current_password: "", new_password: "" });

  useEffect(() => {
    if (settings) setForm(settings);
  }, [settings]);

  if (!form) return <Spinner />;

  const save = async () => {
    try {
      await api.put("/settings", {
        ...form,
        tax_rate: Number(form.tax_rate) || 0,
        service_charge_rate: Number(form.service_charge_rate) || 0,
        default_delivery_fee: Number(form.default_delivery_fee) || 0,
        shift_variance_tolerance: Number(form.shift_variance_tolerance) || 0,
        clock_in_early_minutes: Number(form.clock_in_early_minutes) || 0,
        late_grace_minutes: Number(form.late_grace_minutes) || 0,
        weekly_overtime_hours: Number(form.weekly_overtime_hours) || 0,
        variance_alert_pct: Number(form.variance_alert_pct) || 0,
        kitchen_delay_minutes: Number(form.kitchen_delay_minutes) || 0,
        staffing_orders_per_person: Number(form.staffing_orders_per_person) || 0,
      });
      await refreshSettings();
      toast("Settings saved");
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const changePw = async () => {
    try {
      await api.post("/auth/change-password", pw);
      setPw({ current_password: "", new_password: "" });
      toast("Password changed");
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const set = (k: keyof AppSettings, v: string) => setForm({ ...form, [k]: v });

  return (
    <div className="max-w-3xl">
      <PageHeader title="Settings" subtitle="Restaurant profile, taxes and charges" actions={<AsyncButton onClick={save}><Save size={16} /> Save settings</AsyncButton>} />
      <div className="card grid gap-4 p-5 sm:grid-cols-2">
        <Field label="Restaurant name" className="sm:col-span-2"><input className="input" value={form.restaurant_name} onChange={(e) => set("restaurant_name", e.target.value)} /></Field>
        <Field label="Address" className="sm:col-span-2"><input className="input" value={form.address} onChange={(e) => set("address", e.target.value)} /></Field>
        <Field label="Phone"><input className="input" value={form.phone} onChange={(e) => set("phone", e.target.value)} /></Field>
        <Field label="Currency symbol"><input className="input" value={form.currency} onChange={(e) => set("currency", e.target.value)} /></Field>
        <Field label="Tax rate % (applied after discount + service)"><input className="input" type="number" min={0} step="0.01" value={form.tax_rate} onChange={(e) => set("tax_rate", e.target.value)} /></Field>
        <Field label="Service charge % (dine-in only)"><input className="input" type="number" min={0} step="0.01" value={form.service_charge_rate} onChange={(e) => set("service_charge_rate", e.target.value)} /></Field>
        <Field label="Default delivery fee"><input className="input" type="number" min={0} step="0.01" value={form.default_delivery_fee} onChange={(e) => set("default_delivery_fee", e.target.value)} /></Field>
        <Field label="Receipt footer" className="sm:col-span-2"><input className="input" value={form.receipt_footer} onChange={(e) => set("receipt_footer", e.target.value)} /></Field>
      </div>

      <div className="card mt-6 p-5">
        <h3 className="font-semibold">Inventory method</h3>
        <p className="mb-4 text-sm text-slate-500">
          How ingredient usage and food cost are recorded. You can switch at any time; the change applies to orders completed from then on. Save settings to apply.
        </p>
        <div className="grid gap-3 md:grid-cols-2">
          {(
            [
              {
                key: "issue",
                icon: PackageMinus,
                title: "Store → Kitchen issue",
                text: "The storekeeper issues ingredients to the kitchen. Food cost = value issued. Sales do not change stock. Simple, no recipes needed.",
              },
              {
                key: "recipe",
                icon: BookOpenCheck,
                title: "Recipe mapping",
                text: "Each dish has a recipe. Completing an order automatically deducts its ingredients. Food cost = recipe cost of dishes sold.",
              },
            ] as const
          ).map((o) => (
            <button
              key={o.key}
              type="button"
              onClick={() => setForm({ ...form, inventory_mode: o.key })}
              className={clsx(
                "rounded-xl border-2 p-4 text-left transition",
                form.inventory_mode === o.key ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:border-slate-300",
              )}
            >
              <div className="flex items-center gap-2 font-semibold">
                <o.icon size={18} className={form.inventory_mode === o.key ? "text-brand-600" : "text-slate-400"} />
                {o.title}
                {form.inventory_mode === o.key && <span className="ml-auto rounded-full bg-brand-600 px-2 py-0.5 text-xs text-white">Selected</span>}
              </div>
              <p className="mt-1 text-sm text-slate-600">{o.text}</p>
            </button>
          ))}
        </div>
        {form.inventory_mode === "recipe" && (
          <div className="mt-4 rounded-lg bg-slate-50 p-4">
            <div className="label">Deduct recipe ingredients from</div>
            <div className="flex flex-wrap gap-4 text-sm">
              <label className="flex items-start gap-2">
                <input type="radio" className="mt-1" checked={form.recipe_stock_location === "kitchen"} onChange={() => setForm({ ...form, recipe_stock_location: "kitchen" })} />
                <span>
                  <b>Kitchen stock</b> - keep issuing from store to kitchen; sales consume kitchen stock. Best for spotting kitchen waste (see Ingredient Usage Variance report).
                </span>
              </label>
              <label className="flex items-start gap-2">
                <input type="radio" className="mt-1" checked={form.recipe_stock_location === "store"} onChange={() => setForm({ ...form, recipe_stock_location: "store" })} />
                <span>
                  <b>Store stock</b> - no separate kitchen store; sales consume store stock directly. Issues to kitchen become optional.
                </span>
              </label>
            </div>
            <p className="mt-3 text-xs text-slate-500">
              Set up recipes under <Link href="/menu" className="text-brand-700 underline">Menu Management</Link> (Recipe button on each item). Dishes without a recipe are sold without deducting stock. Stock may go below zero if purchases or issues were not recorded - sales are never blocked.
            </p>
          </div>
        )}
      </div>
      <div className="card mt-6 p-5">
        <h3 className="font-semibold">Cash shifts</h3>
        <p className="mb-4 text-sm text-slate-500">
          Cashiers open a shift with the cash float and close it by counting the drawer on the{" "}
          <Link href="/shifts" className="text-brand-700 underline">Cash Shifts</Link> page. Save settings to apply.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-3">
            <Toggle
              checked={form.require_open_shift}
              onChange={(v) => setForm({ ...form, require_open_shift: v })}
              label="Require an open shift to take payments"
            />
            <Toggle
              checked={form.blind_close}
              onChange={(v) => setForm({ ...form, blind_close: v })}
              label="Blind close (cashiers count without seeing the expected cash)"
            />
          </div>
          <Field label="Allowed over / short before a note is required">
            <input className="input" type="number" min={0} step="0.01" value={form.shift_variance_tolerance} onChange={(e) => set("shift_variance_tolerance", e.target.value)} />
          </Field>
        </div>
      </div>
      <div className="card mt-6 p-5">
        <h3 className="font-semibold">Staff schedule & time clock</h3>
        <p className="mb-4 text-sm text-slate-500">
          Plan shifts on the <Link href="/staff/schedule" className="text-brand-700 underline">Staff Schedule</Link> and track hours on the{" "}
          <Link href="/staff/time-clock" className="text-brand-700 underline">Time Clock</Link>. Save settings to apply.
        </p>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Clock-in opens (minutes before a shift)">
            <input className="input" type="number" min={0} max={240} value={form.clock_in_early_minutes} onChange={(e) => set("clock_in_early_minutes", e.target.value)} />
          </Field>
          <Field label="Late after (minutes past the start)">
            <input className="input" type="number" min={0} max={120} value={form.late_grace_minutes} onChange={(e) => set("late_grace_minutes", e.target.value)} />
          </Field>
          <Field label="Overtime after (hours per week, 0 = off)">
            <input className="input" type="number" min={0} max={168} step="0.5" value={form.weekly_overtime_hours} onChange={(e) => set("weekly_overtime_hours", e.target.value)} />
          </Field>
        </div>
        <div className="mt-4 space-y-3">
          <Toggle
            checked={form.require_schedule_for_clock_in}
            onChange={(v) => setForm({ ...form, require_schedule_for_clock_in: v })}
            label="Staff can only clock in for a published shift"
          />
          <Toggle
            checked={form.require_clock_in_for_till}
            onChange={(v) => setForm({ ...form, require_clock_in_for_till: v })}
            label="Cashiers must be clocked in to open a cash shift, and close it before clocking out"
          />
        </div>
      </div>
      <div className="card mt-6 p-5">
        <h3 className="font-semibold">AI morning brief</h3>
        <p className="mb-4 text-sm text-slate-500">
          Each morning the AI writes a short brief on the dashboard for managers: yesterday against the same day last week, stock to
          reorder, and unusual discounts, voids or cash over/short. Managers can also refresh it any time. It needs an AI provider set
          up on the server. Save settings to apply.
        </p>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Time (each morning)">
            <input
              className="input"
              type="time"
              value={form.insights_time}
              disabled={!form.insights_enabled}
              onChange={(e) => set("insights_time", e.target.value)}
            />
          </Field>
        </div>
        <div className="mt-4">
          <Toggle
            checked={form.insights_enabled}
            onChange={(v) => setForm({ ...form, insights_enabled: v })}
            label="Prepare the brief automatically every morning"
          />
        </div>
      </div>
      <div className="card mt-6 p-5">
        <h3 className="font-semibold">Loss prevention & kitchen alerts</h3>
        <p className="mb-4 text-sm text-slate-500">
          Each night the app scans the day before for unusual discounts, voids or removed payments per staff member, cash shifts over or
          short, ingredients used more than sales explain, and busy hours with too few people on the roster. Kitchen tickets that wait too
          long show on the Kitchen Display and on <Link href="/alerts" className="text-brand-700 underline">Alerts</Link>. Detection doesn&apos;t
          need AI; when an AI provider is set up it adds a short explanation to each alert. Use 0 to switch a check off. Save settings to apply.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Nightly scan time">
            <input className="input" type="time" value={form.loss_scan_time} disabled={!form.loss_scan_enabled} onChange={(e) => set("loss_scan_time", e.target.value)} />
          </Field>
          <Field label="Kitchen ticket is late after (minutes)">
            <input className="input" type="number" min={0} max={240} value={form.kitchen_delay_minutes} onChange={(e) => set("kitchen_delay_minutes", e.target.value)} />
          </Field>
          <Field label="Flag an ingredient used more than sales explain by (%)">
            <input className="input" type="number" min={0} max={1000} step="1" value={form.variance_alert_pct} onChange={(e) => set("variance_alert_pct", e.target.value)} />
          </Field>
          <Field label="Short-staffed above (orders per person per hour)">
            <input className="input" type="number" min={0} max={1000} step="0.5" value={form.staffing_orders_per_person} onChange={(e) => set("staffing_orders_per_person", e.target.value)} />
          </Field>
        </div>
        <div className="mt-4">
          <Toggle
            checked={form.loss_scan_enabled}
            onChange={(v) => setForm({ ...form, loss_scan_enabled: v })}
            label="Scan the day before automatically every night"
          />
        </div>
      </div>
      <div className="card mt-6 p-5">
        <h3 className="font-semibold">Online ordering (web chat and WhatsApp)</h3>
        <p className="mb-4 text-sm text-slate-500">
          Customers chat with an AI assistant at <span className="font-mono">/order</span> on this app&apos;s address (and on WhatsApp, once it is
          set up on the server). It answers from your menu and these settings, builds the order, reads it back with the total and sends it
          to the <Link href="/online-orders" className="text-brand-700 underline">Online Orders</Link> screen. Nothing reaches the kitchen
          until a staff member accepts it. It needs an AI provider set up on the server. Save settings to apply.
        </p>
        <div className="space-y-3">
          <Toggle
            checked={form.online_ordering_enabled}
            onChange={(v) => setForm({ ...form, online_ordering_enabled: v })}
            label="Take orders by chat"
          />
          <Toggle
            checked={form.online_ordering_takeaway}
            onChange={(v) => setForm({ ...form, online_ordering_takeaway: v })}
            label="Takeaway (customer collects)"
          />
          <Toggle
            checked={form.online_ordering_delivery}
            onChange={(v) => setForm({ ...form, online_ordering_delivery: v })}
            label="Delivery (default delivery fee above)"
          />
        </div>
        <Field label="Opening hours the assistant tells customers" className="mt-4">
          <input
            className="input"
            maxLength={255}
            placeholder="e.g. Every day 12:00 to 23:30, Friday from 14:00"
            value={form.opening_hours}
            onChange={(e) => set("opening_hours", e.target.value)}
          />
        </Field>
      </div>
      <div className="card mt-6 grid gap-4 p-5 sm:grid-cols-3">
        <h3 className="font-semibold sm:col-span-3">Change my password</h3>
        <Field label="Current password"><input className="input" type="password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
        <Field label="New password"><input className="input" type="password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
        <div className="flex items-end"><button className="btn-secondary" disabled={!pw.current_password || pw.new_password.length < 6} onClick={changePw}>Change password</button></div>
      </div>
    </div>
  );
}
