"use client";

import clsx from "clsx";
import { ChevronLeft, ChevronRight, Copy, Plus, Send, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import ExportButton from "@/components/ExportButton";
import { AsyncButton, Badge, ErrorBox, Field, Modal, PageHeader, Spinner, StatCard, Toggle, useConfirm, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { isoDate, money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Roster, RosterShift, StaffMember } from "@/lib/types";

const POSITIONS = ["Manager", "Cashier", "Floor", "Host", "Grill", "Tandoor", "Prep", "Dishwash", "Rider", "Store"];

function monday(d: Date): Date {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  x.setDate(x.getDate() - ((x.getDay() + 6) % 7));
  return x;
}

function addDays(d: Date, n: number): Date {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}

const dayLabel = (d: Date) => d.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short" });
const hrs = (h: number) => `${Number(h).toLocaleString("en-US", { maximumFractionDigits: 2 })} h`;

type Form = {
  id?: number;
  user_id: number | "";
  shift_date: string;
  start_time: string;
  end_time: string;
  break_minutes: string;
  position: string;
  notes: string;
  publish: boolean;
  status?: RosterShift["status"];
};

export default function SchedulePage() {
  const { hasRole, user } = useAuth();
  const isManager = hasRole("manager");
  const toast = useToast();
  const confirm = useConfirm();
  const [week, setWeek] = useState(() => monday(new Date()));
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(week, i)), [week]);
  const from = isoDate(week);
  const to = isoDate(addDays(week, 6));
  const roster = useApi<Roster>("/staff/roster", { date_from: from, date_to: to, include_cancelled: true });
  const members = useApi<StaffMember[]>("/staff/members");
  const [form, setForm] = useState<Form | null>(null);

  const shifts = roster.data?.shifts ?? [];
  const drafts = shifts.filter((s) => s.status === "draft").length;
  const people = useMemo(() => {
    const list = [...(members.data ?? [])];
    // staff who left still show if they have shifts this week
    for (const s of shifts) {
      if (!list.some((m) => m.id === s.user_id)) list.push({ id: s.user_id, full_name: s.user_name, role: s.user_role, hourly_rate: null });
    }
    // staff see only people on the roster this week, with themselves first
    const shown = isManager ? list : list.filter((m) => m.id === user?.id || shifts.some((s) => s.user_id === m.id));
    return shown.sort((a, b) => (a.id === user?.id ? -1 : b.id === user?.id ? 1 : a.full_name.localeCompare(b.full_name)));
  }, [members.data, shifts, isManager, user?.id]);

  const cell = (userId: number, day: string) => shifts.filter((s) => s.user_id === userId && s.shift_date === day);
  const personTotal = (id: number) => roster.data?.people.find((p) => p.user_id === id);
  const dayTotal = (day: string) => roster.data?.days.find((d) => d.day === day);

  const openNew = (userId: number | "", day: string) =>
    setForm({ user_id: userId, shift_date: day, start_time: "12:00", end_time: "21:00", break_minutes: "60", position: "", notes: "", publish: false });
  const openEdit = (s: RosterShift) =>
    setForm({
      id: s.id, user_id: s.user_id, shift_date: s.shift_date, start_time: s.start_time, end_time: s.end_time,
      break_minutes: String(s.break_minutes), position: s.position, notes: s.notes, publish: false, status: s.status,
    });

  const save = async () => {
    if (!form || form.user_id === "") return toast("Pick a staff member", "error");
    const body = { ...form, break_minutes: Number(form.break_minutes) || 0 };
    try {
      if (form.id) await api.put(`/staff/roster/${form.id}`, body);
      else await api.post("/staff/roster", body);
      toast(form.id ? "Shift updated" : form.publish ? "Shift added and published" : "Shift added as a draft");
      setForm(null);
      roster.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const remove = async () => {
    if (!form?.id) return;
    const published = form.status === "published";
    const ok = await confirm({
      title: published ? "Cancel this shift?" : "Delete this draft?",
      message: published ? "Staff have seen this shift, so it stays on the roster marked as cancelled." : "The draft shift is deleted.",
      confirmText: published ? "Cancel shift" : "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      const r = await api.del<{ result: string }>(`/staff/roster/${form.id}`);
      toast(r.result === "cancelled" ? "Shift cancelled" : "Draft deleted");
      setForm(null);
      roster.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const publish = async () => {
    try {
      const r = await api.post<{ published: number }>("/staff/roster/publish", { date_from: from, date_to: to });
      toast(r.published ? `${r.published} shifts published` : "Nothing to publish", r.published ? "success" : "info");
      roster.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const copyLastWeek = async () => {
    const ok = await confirm({
      title: "Copy last week's shifts?",
      message: "Last week's shifts are added to this week as drafts. Shifts that would overlap one already here are skipped.",
      confirmText: "Copy shifts",
    });
    if (!ok) return;
    try {
      const r = await api.post<{ created: number; skipped: { user_name: string; shift_date: string; reason: string }[] }>(
        "/staff/roster/copy-week",
        { from_week: isoDate(addDays(week, -7)), to_week: from },
      );
      toast(`${r.created} shifts copied as drafts${r.skipped.length ? `, ${r.skipped.length} skipped` : ""}`, r.created ? "success" : "info");
      roster.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const exportSheets = () => [
    {
      name: "Roster",
      rows: shifts.filter((s) => s.status !== "cancelled"),
      columns: [
        { header: "Date", value: (s: RosterShift) => s.shift_date, type: "date" as const },
        { header: "Staff", value: (s: RosterShift) => s.user_name },
        { header: "Position", value: (s: RosterShift) => s.position },
        { header: "Start", value: (s: RosterShift) => s.start_time },
        { header: "End", value: (s: RosterShift) => s.end_time },
        { header: "Break (min)", value: (s: RosterShift) => s.break_minutes, type: "number" as const },
        { header: "Paid hours", value: (s: RosterShift) => s.paid_hours, type: "qty" as const },
        { header: "Status", value: (s: RosterShift) => s.status },
        ...(isManager ? [{ header: "Est. cost", value: (s: RosterShift) => s.estimated_cost, type: "money" as const }] : []),
      ],
    },
  ];

  return (
    <div>
      <PageHeader
        title="Staff Schedule"
        subtitle={isManager ? "Plan who works when, then publish the week so staff can see it" : "Your shifts and your team's for the week"}
        actions={
          <>
            <ExportButton filename={`Roster_${from}`} sheets={exportSheets} disabled={!shifts.length} />
            {isManager && (
              <>
                <AsyncButton className="btn-secondary" onClick={copyLastWeek}><Copy size={16} /> Copy last week</AsyncButton>
                <AsyncButton onClick={publish} disabled={!drafts}><Send size={16} /> Publish week{drafts ? ` (${drafts})` : ""}</AsyncButton>
              </>
            )}
          </>
        }
      />
      <ErrorBox message={roster.error || members.error} />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <button className="btn-secondary btn-sm" onClick={() => setWeek(addDays(week, -7))} aria-label="Previous week"><ChevronLeft size={16} /></button>
        <div className="min-w-[13rem] text-center font-semibold">{dayLabel(week)} - {dayLabel(addDays(week, 6))}</div>
        <button className="btn-secondary btn-sm" onClick={() => setWeek(addDays(week, 7))} aria-label="Next week"><ChevronRight size={16} /></button>
        <button className="btn-ghost btn-sm" onClick={() => setWeek(monday(new Date()))}>This week</button>
      </div>

      {isManager && roster.data && (
        <div className="mb-4 grid gap-3 sm:grid-cols-4">
          <StatCard label="Shifts" value={roster.data.shift_count} />
          <StatCard label="Paid hours" value={hrs(roster.data.paid_hours)} />
          <StatCard label="Est. labour cost" value={money(roster.data.estimated_cost)} sub="Hourly rates are set on the Users page" />
          <StatCard label="Drafts" value={drafts} sub={drafts ? "Staff cannot see drafts until you publish" : "Everything is published"} tone={drafts ? "red" : "green"} />
        </div>
      )}

      <div className="card overflow-x-auto">
        {!roster.data || !members.data ? (
          <Spinner />
        ) : (
          <table className="w-full min-w-[60rem] border-collapse text-sm">
            <thead>
              <tr className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="w-44 border-b border-slate-200 px-3 py-2">Staff</th>
                {days.map((d) => (
                  <th key={d.toISOString()} className={clsx("border-b border-l border-slate-200 px-2 py-2", isoDate(d) === isoDate() && "bg-brand-50 text-brand-700")}>{dayLabel(d)}</th>
                ))}
                <th className="w-24 border-b border-l border-slate-200 px-2 py-2 text-right">Hours</th>
              </tr>
            </thead>
            <tbody>
              {people.length === 0 && (
                <tr><td colSpan={9} className="p-10 text-center text-slate-400">No shifts published for this week yet.</td></tr>
              )}
              {people.map((m) => {
                const total = personTotal(m.id);
                return (
                  <tr key={m.id} className={clsx(m.id === user?.id && "bg-amber-50/60")}>
                    <td className="border-b border-slate-100 px-3 py-2 align-top">
                      <div className="font-medium">{m.full_name}{m.id === user?.id && <span className="ml-1 text-xs text-slate-400">(you)</span>}</div>
                      <div className="text-xs capitalize text-slate-500">{m.role}{isManager && m.hourly_rate ? ` · ${money(m.hourly_rate)}/h` : ""}</div>
                    </td>
                    {days.map((d) => {
                      const day = isoDate(d);
                      return (
                        <td key={day} className="group border-b border-l border-slate-100 p-1 align-top">
                          <div className="flex min-h-[3.5rem] flex-col gap-1">
                            {cell(m.id, day).map((s) => (
                              <button
                                key={s.id}
                                disabled={!isManager || s.status === "cancelled"}
                                onClick={() => openEdit(s)}
                                className={clsx(
                                  "rounded-md border px-2 py-1 text-left text-xs",
                                  s.status === "published" && "border-brand-200 bg-brand-50 text-brand-900",
                                  s.status === "draft" && "border-dashed border-slate-300 bg-white text-slate-700",
                                  s.status === "cancelled" && "border-slate-200 bg-slate-50 text-slate-400 line-through",
                                  isManager && s.status !== "cancelled" && "hover:ring-2 hover:ring-brand-300",
                                )}
                                title={s.notes || undefined}
                              >
                                <div className="font-semibold">{s.start_time}-{s.end_time}</div>
                                <div className="truncate">{s.position || "Shift"}{s.break_minutes ? ` · ${s.break_minutes}m break` : ""}</div>
                                {s.status === "draft" && <div className="text-[10px] font-semibold uppercase text-slate-400">Draft</div>}
                              </button>
                            ))}
                            {isManager && (
                              <button
                                className="mt-auto hidden items-center justify-center rounded-md border border-dashed border-slate-300 py-0.5 text-slate-400 hover:text-brand-600 group-hover:flex"
                                onClick={() => openNew(m.id, day)}
                                aria-label={`Add shift for ${m.full_name} on ${day}`}
                              >
                                <Plus size={14} />
                              </button>
                            )}
                          </div>
                        </td>
                      );
                    })}
                    <td className="border-b border-l border-slate-100 px-2 py-2 text-right align-top">
                      <div className="font-semibold">{total ? hrs(total.paid_hours) : "-"}</div>
                      {isManager && total?.estimated_cost != null && <div className="text-xs text-slate-500">{money(total.estimated_cost)}</div>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
            {isManager && (
              <tfoot>
                <tr className="bg-slate-50 text-xs">
                  <td className="px-3 py-2 font-semibold">Day total</td>
                  {days.map((d) => {
                    const t = dayTotal(isoDate(d));
                    return (
                      <td key={d.toISOString()} className="border-l border-slate-200 px-2 py-2">
                        {t ? <><div className="font-semibold">{hrs(t.paid_hours)} · {t.shifts} staff</div><div className="text-slate-500">{money(t.estimated_cost)}</div></> : "-"}
                      </td>
                    );
                  })}
                  <td className="border-l border-slate-200 px-2 py-2 text-right font-semibold">{hrs(roster.data.paid_hours)}</td>
                </tr>
              </tfoot>
            )}
          </table>
        )}
      </div>
      {isManager && (
        <p className="mt-2 text-xs text-slate-500">
          Hover a day to add a shift, click a shift to change it. Dashed shifts are drafts. An end time before the start time means the shift ends the next day.
        </p>
      )}

      <Modal
        open={!!form}
        onClose={() => setForm(null)}
        title={form?.id ? "Edit shift" : "Add shift"}
        footer={
          <>
            {form?.id && (
              <button className="btn-danger mr-auto" onClick={remove}><Trash2 size={16} /> {form.status === "published" ? "Cancel shift" : "Delete"}</button>
            )}
            <AsyncButton onClick={save}>Save</AsyncButton>
          </>
        }
      >
        {form && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Staff member" className="sm:col-span-2">
              <select className="input" value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value ? Number(e.target.value) : "" })}>
                <option value="">Pick...</option>
                {(members.data ?? []).map((m) => <option key={m.id} value={m.id}>{m.full_name} ({m.role})</option>)}
              </select>
            </Field>
            <Field label="Date"><input className="input" type="date" value={form.shift_date} onChange={(e) => setForm({ ...form, shift_date: e.target.value })} /></Field>
            <Field label="Position">
              <input className="input" list="positions" value={form.position} maxLength={40} onChange={(e) => setForm({ ...form, position: e.target.value })} />
              <datalist id="positions">{POSITIONS.map((p) => <option key={p} value={p} />)}</datalist>
            </Field>
            <Field label="Start"><input className="input" type="time" value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} /></Field>
            <Field label="End"><input className="input" type="time" value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} /></Field>
            <Field label="Unpaid break (minutes)"><input className="input" type="number" min={0} value={form.break_minutes} onChange={(e) => setForm({ ...form, break_minutes: e.target.value })} /></Field>
            <Field label="Note"><input className="input" value={form.notes} maxLength={255} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></Field>
            {form.end_time && form.start_time && form.end_time <= form.start_time && (
              <p className="text-xs text-amber-700 sm:col-span-2">This shift ends the next day.</p>
            )}
            {form.id ? (
              <div className="sm:col-span-2">{form.status === "published" ? <Badge color="green">PUBLISHED</Badge> : <Badge>DRAFT</Badge>}</div>
            ) : (
              <div className="sm:col-span-2"><Toggle checked={form.publish} onChange={(v) => setForm({ ...form, publish: v })} label="Publish now (staff see it straight away)" /></div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
