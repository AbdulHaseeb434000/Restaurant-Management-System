"use client";

import clsx from "clsx";
import { AlarmClock, CheckCheck, Coffee, LogIn, LogOut, Pencil, Plus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import ExportButton from "@/components/ExportButton";
import { AsyncButton, Badge, Empty, ErrorBox, Field, Modal, PageHeader, Spinner, StatCard, StatusBadge, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dateOnly, dateTime, daysAgo, isoDate, minutesSince, money, timeOnly } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { ClockStatus, StaffMember, TimeEntry, Timesheet, TimesheetRow } from "@/lib/types";

const hrs = (h: number) => `${Number(h).toLocaleString("en-US", { maximumFractionDigits: 2 })} h`;

function duration(minutes: number) {
  const h = Math.floor(minutes / 60);
  return `${h}h ${String(minutes % 60).padStart(2, "0")}m`;
}

/** yyyy-mm-ddThh:mm in the browser's timezone, for datetime-local inputs */
function localInput(v: string | Date | null | undefined): string {
  if (!v) return "";
  const d = new Date(v);
  return `${isoDate(d)}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

const toIso = (v: string) => (v ? new Date(v).toISOString() : null);

function Flags({ e }: { e: TimeEntry }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      {e.is_late && <Badge color="yellow">LATE {e.late_minutes}m</Badge>}
      {e.left_early && <Badge color="yellow">LEFT {e.left_early_minutes}m EARLY</Badge>}
      {!e.roster_shift_id && <Badge>UNSCHEDULED</Badge>}
      {e.needs_attention && <Badge color="red">STILL CLOCKED IN?</Badge>}
      {e.edited_at && <span title={`${e.edited_by_name ?? ""}: ${e.edit_reason}`}><Badge color="blue">EDITED</Badge></span>}
    </span>
  );
}

export default function TimeClockPage() {
  const { hasRole } = useAuth();
  const isManager = hasRole("manager");
  const [tab, setTab] = useState<"now" | "entries" | "timesheet">(isManager ? "now" : "entries");
  const [dateFrom, setDateFrom] = useState(daysAgo(6));
  const [dateTo, setDateTo] = useState(isoDate());

  return (
    <div>
      <PageHeader title="Time Clock" subtitle={isManager ? "Clock in and out, see who is working, correct and approve hours" : "Clock in and out, take breaks and check your hours"} />
      <MyClock />

      <div className="mb-3 mt-8 flex flex-wrap items-end justify-between gap-3">
        <div className="flex gap-1 rounded-lg bg-slate-100 p-1">
          {isManager && <TabButton active={tab === "now"} onClick={() => setTab("now")}>On the clock</TabButton>}
          <TabButton active={tab === "entries"} onClick={() => setTab("entries")}>{isManager ? "Time entries" : "My time entries"}</TabButton>
          <TabButton active={tab === "timesheet"} onClick={() => setTab("timesheet")}>{isManager ? "Timesheet" : "My hours"}</TabButton>
        </div>
        {tab !== "now" && (
          <div className="card flex flex-wrap gap-3 p-3">
            <Field label="From"><input type="date" className="input" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></Field>
            <Field label="To"><input type="date" className="input" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></Field>
          </div>
        )}
      </div>
      {tab === "now" && isManager && <OnTheClock />}
      {tab === "entries" && <Entries dateFrom={dateFrom} dateTo={dateTo} isManager={isManager} />}
      {tab === "timesheet" && <TimesheetView dateFrom={dateFrom} dateTo={dateTo} isManager={isManager} />}
    </div>
  );
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button className={clsx("rounded-md px-3 py-1.5 text-sm font-medium", active ? "bg-white shadow-sm" : "text-slate-600 hover:text-slate-900")} onClick={onClick}>
      {children}
    </button>
  );
}

// --------------------------------------------------------------------------- my clock

function useTick(ms = 30000) {
  const [, setT] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setT((t) => t + 1), ms);
    return () => clearInterval(id);
  }, [ms]);
}

function MyClock() {
  const toast = useToast();
  const status = useApi<ClockStatus>("/staff/clock/me");
  const [notes, setNotes] = useState("");
  useTick();
  const s = status.data;

  const act = async (path: string, done: string) => {
    try {
      const r = await api.post<ClockStatus>(`/staff/clock/${path}`, { notes });
      status.setData(r);
      setNotes("");
      toast(done);
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  if (!s) return status.error ? <ErrorBox message={status.error} /> : <Spinner />;
  const e = s.entry;
  const workedNow = e ? minutesSince(e.clock_in_at) - e.break_minutes : 0;

  return (
    <div className="card max-w-3xl p-5">
      <div className="flex flex-wrap items-start gap-4">
        <div className={clsx("rounded-xl p-3", e ? (e.on_break ? "bg-amber-50 text-amber-600" : "bg-emerald-50 text-emerald-600") : "bg-slate-100 text-slate-500")}>
          {e?.on_break ? <Coffee size={28} /> : <AlarmClock size={28} />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="text-lg font-semibold">
            {!e ? "You are clocked out" : e.on_break ? "You are on a break" : "You are clocked in"}
          </div>
          {e ? (
            <div className="text-sm text-slate-600">
              Since {timeOnly(e.clock_in_at)} · worked {duration(Math.max(0, workedNow))}
              {e.break_minutes > 0 && ` · breaks ${duration(e.break_minutes)}`}
              {e.on_break && e.break_started_at && ` · on break since ${timeOnly(e.break_started_at)}`}
              <div className="mt-1"><Flags e={e} /></div>
            </div>
          ) : null}
          <div className="mt-1 text-sm text-slate-500">
            {s.shift
              ? <>Your shift: <b>{dateOnly(s.shift.start_at)} {timeOnly(s.shift.start_at)}-{timeOnly(s.shift.end_at)}</b>{s.shift.position && ` (${s.shift.position})`}{s.shift.break_minutes ? `, ${s.shift.break_minutes} min break` : ""}</>
              : "No upcoming shift on the published schedule."}
          </div>
          {s.open_cash_shift && (
            <div className="mt-1 text-sm text-amber-700">
              Cash shift {s.open_cash_shift} is open{s.require_clock_in_for_till ? ". Close it on the Cash Shifts page before you clock out." : "."}
            </div>
          )}
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-end gap-2">
        <Field label="Note (optional)" className="min-w-[14rem] flex-1">
          <input className="input" value={notes} maxLength={255} onChange={(ev) => setNotes(ev.target.value)} />
        </Field>
        {!e && <AsyncButton className="btn-primary" onClick={() => act("in", "Clocked in")}><LogIn size={16} /> Clock in</AsyncButton>}
        {e && !e.on_break && <AsyncButton className="btn-secondary" onClick={() => act("break/start", "Break started")}><Coffee size={16} /> Start break</AsyncButton>}
        {e?.on_break && <AsyncButton className="btn-secondary" onClick={() => act("break/end", "Break ended")}><Coffee size={16} /> End break</AsyncButton>}
        {e && <AsyncButton className="btn-danger" onClick={() => act("out", "Clocked out")}><LogOut size={16} /> Clock out</AsyncButton>}
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- manager: on the clock now

function OnTheClock() {
  const toast = useToast();
  const now = useApi<TimeEntry[]>("/staff/clock/on-now", undefined, { refreshMs: 60000 });
  const members = useApi<StaffMember[]>("/staff/members");
  const [who, setWho] = useState<number | "">("");
  useTick();

  const act = async (path: string, userId: number, done: string) => {
    try {
      await api.post(`/staff/clock/${path}`, { user_id: userId });
      toast(done);
      now.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };
  const onIds = new Set((now.data ?? []).map((e) => e.user_id));

  return (
    <div>
      <ErrorBox message={now.error} />
      <div className="card mb-3 flex flex-wrap items-end gap-2 p-3">
        <Field label="Clock someone in" className="min-w-[14rem]">
          <select className="input" value={who} onChange={(e) => setWho(e.target.value ? Number(e.target.value) : "")}>
            <option value="">Pick a staff member...</option>
            {(members.data ?? []).filter((m) => !onIds.has(m.id)).map((m) => <option key={m.id} value={m.id}>{m.full_name} ({m.role})</option>)}
          </select>
        </Field>
        <AsyncButton disabled={who === ""} onClick={async () => { if (who !== "") { await act("in", who, "Clocked in"); setWho(""); } }}><LogIn size={16} /> Clock in</AsyncButton>
      </div>
      <div className="card overflow-x-auto">
        {!now.data ? <Spinner /> : now.data.length === 0 ? <Empty message="Nobody is clocked in right now." /> : (
          <table className="table-base">
            <thead><tr><th>Staff</th><th>Since</th><th>Shift</th><th className="text-right">Worked</th><th>Status</th><th /></tr></thead>
            <tbody>
              {now.data.map((e) => (
                <tr key={e.id}>
                  <td><div className="font-medium">{e.user_name}</div><div className="text-xs capitalize text-slate-500">{e.user_role}</div></td>
                  <td className="whitespace-nowrap">{timeOnly(e.clock_in_at)}</td>
                  <td className="whitespace-nowrap">{e.scheduled_start ? `${timeOnly(e.scheduled_start)}-${timeOnly(e.scheduled_end)}` : "-"} {e.position && <span className="text-xs text-slate-500">{e.position}</span>}</td>
                  <td className="text-right">{duration(Math.max(0, minutesSince(e.clock_in_at) - e.break_minutes))}</td>
                  <td>
                    <div className="flex flex-wrap gap-1">
                      {e.on_break ? <Badge color="yellow">ON BREAK</Badge> : <Badge color="green">WORKING</Badge>}
                      <Flags e={e} />
                      {e.cash_shifts.map((c) => <Badge key={c} color="purple">{c}</Badge>)}
                    </div>
                  </td>
                  <td className="whitespace-nowrap text-right">
                    {e.on_break
                      ? <AsyncButton className="btn-ghost btn-sm" onClick={() => act("break/end", e.user_id, "Break ended")}>End break</AsyncButton>
                      : <AsyncButton className="btn-ghost btn-sm" onClick={() => act("break/start", e.user_id, "Break started")}>Break</AsyncButton>}
                    <AsyncButton className="btn-ghost btn-sm text-red-600" onClick={() => act("out", e.user_id, `${e.user_name} clocked out`)}>Clock out</AsyncButton>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- time entries

type EditForm = { id?: number; user_id: number | ""; clock_in_at: string; clock_out_at: string; break_minutes: string; reason: string; open?: boolean };

function Entries({ dateFrom, dateTo, isManager }: { dateFrom: string; dateTo: string; isManager: boolean }) {
  const toast = useToast();
  const { user } = useAuth();
  const [userId, setUserId] = useState<number | "">("");
  const [status, setStatus] = useState("");
  const list = useApi<TimeEntry[]>("/staff/time-entries", { date_from: dateFrom, date_to: dateTo, user_id: userId || undefined, status: status || undefined });
  const members = useApi<StaffMember[]>(isManager ? "/staff/members" : null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [form, setForm] = useState<EditForm | null>(null);

  const approvable = useMemo(
    () => (list.data ?? []).filter((e) => e.status === "closed" && (e.user_id !== user?.id || user?.role === "admin")),
    [list.data, user],
  );
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const approve = async () => {
    try {
      const r = await api.post<{ approved: number }>("/staff/time-entries/approve", { entry_ids: [...selected] });
      toast(`${r.approved} entries approved`);
      setSelected(new Set());
      list.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const save = async () => {
    if (!form) return;
    try {
      if (form.id) {
        await api.put(`/staff/time-entries/${form.id}`, {
          clock_in_at: toIso(form.clock_in_at),
          clock_out_at: toIso(form.clock_out_at),
          break_minutes: form.break_minutes === "" ? null : Number(form.break_minutes),
          reason: form.reason,
        });
      } else {
        if (form.user_id === "") return toast("Pick a staff member", "error");
        await api.post("/staff/time-entries", {
          user_id: form.user_id, clock_in_at: toIso(form.clock_in_at), clock_out_at: toIso(form.clock_out_at),
          break_minutes: Number(form.break_minutes) || 0, reason: form.reason,
        });
      }
      toast(form.id ? "Time entry corrected" : "Time entry added");
      setForm(null);
      list.reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const exportSheets = () => [{
    name: "Time entries",
    rows: list.data ?? [],
    columns: [
      { header: "Date", value: (e: TimeEntry) => e.work_date, type: "date" as const },
      { header: "Staff", value: (e: TimeEntry) => e.user_name },
      { header: "Clock in", value: (e: TimeEntry) => e.clock_in_at, type: "datetime" as const },
      { header: "Clock out", value: (e: TimeEntry) => e.clock_out_at, type: "datetime" as const },
      { header: "Break (min)", value: (e: TimeEntry) => e.break_minutes, type: "number" as const },
      { header: "Worked hours", value: (e: TimeEntry) => e.worked_hours, type: "qty" as const },
      { header: "Late (min)", value: (e: TimeEntry) => (e.is_late ? e.late_minutes : 0), type: "number" as const },
      { header: "Status", value: (e: TimeEntry) => e.status },
      { header: "Edit reason", value: (e: TimeEntry) => e.edit_reason },
      ...(isManager ? [{ header: "Est. cost", value: (e: TimeEntry) => e.estimated_cost, type: "money" as const }] : []),
    ],
  }];

  return (
    <div>
      <ErrorBox message={list.error} />
      <div className="mb-3 flex flex-wrap items-end gap-2">
        {isManager && (
          <Field label="Staff">
            <select className="input" value={userId} onChange={(e) => setUserId(e.target.value ? Number(e.target.value) : "")}>
              <option value="">Everyone</option>
              {(members.data ?? []).map((m) => <option key={m.id} value={m.id}>{m.full_name}</option>)}
            </select>
          </Field>
        )}
        <Field label="Status">
          <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All</option>
            <option value="open">Clocked in</option>
            <option value="closed">To approve</option>
            <option value="approved">Approved</option>
          </select>
        </Field>
        <div className="ml-auto flex flex-wrap gap-2">
          <ExportButton filename="Time_entries" sheets={exportSheets} disabled={!list.data?.length} />
          {isManager && (
            <>
              <button className="btn-secondary" onClick={() => setForm({ user_id: "", clock_in_at: "", clock_out_at: "", break_minutes: "0", reason: "" })}><Plus size={16} /> Add missed entry</button>
              <AsyncButton disabled={!selected.size} onClick={approve}><CheckCheck size={16} /> Approve{selected.size ? ` (${selected.size})` : ""}</AsyncButton>
            </>
          )}
        </div>
      </div>
      <div className="card overflow-x-auto">
        {!list.data ? <Spinner /> : list.data.length === 0 ? <Empty message="No time entries in this period." /> : (
          <table className="table-base">
            <thead>
              <tr>
                {isManager && (
                  <th className="w-8">
                    <input
                      type="checkbox"
                      aria-label="Select all to approve"
                      checked={approvable.length > 0 && approvable.every((e) => selected.has(e.id))}
                      onChange={(ev) => setSelected(ev.target.checked ? new Set(approvable.map((e) => e.id)) : new Set())}
                    />
                  </th>
                )}
                <th>Date</th><th>Staff</th><th>Scheduled</th><th>In</th><th>Out</th><th className="text-right">Break</th><th className="text-right">Worked</th>
                {isManager && <th className="text-right">Est. cost</th>}<th>Status</th><th />
              </tr>
            </thead>
            <tbody>
              {list.data.map((e) => (
                <tr key={e.id}>
                  {isManager && (
                    <td>{approvable.some((a) => a.id === e.id) && <input type="checkbox" aria-label="Select to approve" checked={selected.has(e.id)} onChange={() => toggle(e.id)} />}</td>
                  )}
                  <td className="whitespace-nowrap">{dateOnly(e.work_date)}</td>
                  <td>{e.user_name}</td>
                  <td className="whitespace-nowrap text-slate-500">{e.scheduled_start ? `${timeOnly(e.scheduled_start)}-${timeOnly(e.scheduled_end)}` : "-"}</td>
                  <td className="whitespace-nowrap">{timeOnly(e.clock_in_at)}</td>
                  <td className="whitespace-nowrap">{e.clock_out_at ? timeOnly(e.clock_out_at) : <Badge color="blue">IN</Badge>}</td>
                  <td className="text-right">{e.break_minutes}m</td>
                  <td className="text-right font-medium">{hrs(e.worked_hours)}</td>
                  {isManager && <td className="text-right">{money(e.estimated_cost)}</td>}
                  <td>
                    <div className="flex flex-wrap gap-1">
                      <StatusBadge status={e.status === "closed" ? "pending" : e.status} />
                      <Flags e={e} />
                      {e.cash_shifts.map((c) => <Badge key={c} color="purple">{c}</Badge>)}
                    </div>
                    {e.edit_reason && <div className="mt-0.5 text-xs text-slate-500">{e.edit_reason}{e.edited_by_name ? ` (${e.edited_by_name}, ${dateTime(e.edited_at)})` : ""}</div>}
                  </td>
                  <td className="text-right">
                    {isManager && e.status !== "approved" && (
                      <button
                        className="btn-ghost btn-sm"
                        aria-label="Correct"
                        title="Correct times"
                        onClick={() => setForm({ id: e.id, user_id: e.user_id, clock_in_at: localInput(e.clock_in_at), clock_out_at: localInput(e.clock_out_at), break_minutes: String(e.break_minutes), reason: "", open: e.status === "open" })}
                      >
                        <Pencil size={14} />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <Modal open={!!form} onClose={() => setForm(null)} title={form?.id ? "Correct time entry" : "Add missed time entry"} footer={<AsyncButton disabled={!form?.reason.trim()} onClick={save}>Save</AsyncButton>}>
        {form && (
          <div className="grid gap-3 sm:grid-cols-2">
            {!form.id && (
              <Field label="Staff member" className="sm:col-span-2">
                <select className="input" value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value ? Number(e.target.value) : "" })}>
                  <option value="">Pick...</option>
                  {(members.data ?? []).map((m) => <option key={m.id} value={m.id}>{m.full_name} ({m.role})</option>)}
                </select>
              </Field>
            )}
            <Field label="Clock in"><input className="input" type="datetime-local" value={form.clock_in_at} onChange={(e) => setForm({ ...form, clock_in_at: e.target.value })} /></Field>
            <Field label={form.open ? "Clock out (fill in to clock them out)" : "Clock out"}><input className="input" type="datetime-local" value={form.clock_out_at} onChange={(e) => setForm({ ...form, clock_out_at: e.target.value })} /></Field>
            <Field label="Break (minutes)"><input className="input" type="number" min={0} value={form.break_minutes} onChange={(e) => setForm({ ...form, break_minutes: e.target.value })} /></Field>
            <Field label="Reason (kept on the entry)"><input className="input" value={form.reason} maxLength={255} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
            {!form.id && <p className="text-xs text-slate-500 sm:col-span-2">The entry is linked to the person&apos;s rostered shift at that time, if there is one.</p>}
          </div>
        )}
      </Modal>
    </div>
  );
}

// --------------------------------------------------------------------------- timesheet

function TimesheetView({ dateFrom, dateTo, isManager }: { dateFrom: string; dateTo: string; isManager: boolean }) {
  const ts = useApi<Timesheet>("/staff/timesheet", { date_from: dateFrom, date_to: dateTo });
  const t = ts.data;
  const exportSheets = () => [{
    name: "Timesheet",
    rows: t?.rows ?? [],
    columns: [
      { header: "Staff", value: (r: TimesheetRow) => r.user_name },
      { header: "Role", value: (r: TimesheetRow) => r.user_role },
      { header: "Scheduled shifts", value: (r: TimesheetRow) => r.scheduled_shifts, type: "number" as const },
      { header: "Scheduled hours", value: (r: TimesheetRow) => r.scheduled_hours, type: "qty" as const },
      { header: "Worked hours", value: (r: TimesheetRow) => r.worked_hours, type: "qty" as const },
      { header: "Break hours", value: (r: TimesheetRow) => r.break_hours, type: "qty" as const },
      { header: "Overtime hours", value: (r: TimesheetRow) => r.overtime_hours, type: "qty" as const },
      { header: "Late", value: (r: TimesheetRow) => r.late_count, type: "number" as const },
      { header: "No-shows", value: (r: TimesheetRow) => r.no_shows, type: "number" as const },
      { header: "To approve", value: (r: TimesheetRow) => r.unapproved_entries, type: "number" as const },
      ...(isManager
        ? [
            { header: "Hourly rate", value: (r: TimesheetRow) => r.hourly_rate, type: "money" as const },
            { header: "Est. cost", value: (r: TimesheetRow) => r.estimated_cost, type: "money" as const },
          ]
        : []),
    ],
  }];

  return (
    <div>
      <ErrorBox message={ts.error} />
      {!t ? <Spinner /> : (
        <>
          <div className="mb-4 grid gap-3 sm:grid-cols-4">
            <StatCard label="Scheduled" value={hrs(t.scheduled_hours)} />
            <StatCard label="Worked" value={hrs(t.worked_hours)} tone="green" />
            <StatCard label="Overtime" value={hrs(t.overtime_hours)} sub={Number(t.weekly_overtime_hours) ? `Over ${t.weekly_overtime_hours} h a week` : "Overtime is off"} tone={t.overtime_hours ? "red" : "slate"} />
            {isManager && <StatCard label="Est. labour cost" value={money(t.estimated_cost)} sub="Straight time, no overtime premium" />}
          </div>
          <div className="mb-2 flex justify-end"><ExportButton filename="Timesheet" sheets={exportSheets} disabled={!t.rows.length} /></div>
          <div className="card overflow-x-auto">
            {t.rows.length === 0 ? <Empty message="No shifts or hours in this period." /> : (
              <table className="table-base">
                <thead>
                  <tr>
                    <th>Staff</th><th className="text-right">Scheduled</th><th className="text-right">Worked</th><th className="text-right">Difference</th>
                    <th className="text-right">Overtime</th><th className="text-right">Late</th><th className="text-right">No-shows</th><th className="text-right">To approve</th>
                    {isManager && <th className="text-right">Est. cost</th>}
                  </tr>
                </thead>
                <tbody>
                  {t.rows.map((r) => (
                    <tr key={r.user_id}>
                      <td><div className="font-medium">{r.user_name}</div><div className="text-xs capitalize text-slate-500">{r.user_role}</div></td>
                      <td className="text-right">{hrs(r.scheduled_hours)} <span className="text-xs text-slate-400">({r.scheduled_shifts})</span></td>
                      <td className="text-right font-medium">{hrs(r.worked_hours)}</td>
                      <td className={clsx("text-right", r.difference_hours < 0 ? "text-red-600" : r.difference_hours > 0 ? "text-amber-700" : "")}>{r.difference_hours > 0 ? "+" : ""}{hrs(r.difference_hours)}</td>
                      <td className="text-right">{r.overtime_hours ? <span className="font-semibold text-red-600">{hrs(r.overtime_hours)}</span> : "-"}</td>
                      <td className="text-right">{r.late_count ? `${r.late_count} (${r.late_minutes}m)` : "-"}</td>
                      <td className="text-right">{r.no_shows || "-"}</td>
                      <td className="text-right">{r.unapproved_entries || "-"}{r.open_entries ? <span className="ml-1 text-xs text-sky-700">+{r.open_entries} in</span> : null}</td>
                      {isManager && <td className="text-right">{money(r.estimated_cost)}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          {t.no_show_shifts.length > 0 && (
            <div className="card mt-4 p-4">
              <h3 className="mb-2 font-semibold">No-shows</h3>
              <ul className="space-y-1 text-sm">
                {t.no_show_shifts.map((s) => (
                  <li key={s.id}><b>{s.user_name}</b> · {dateOnly(s.shift_date)} {timeOnly(s.start_at)}-{timeOnly(s.end_at)}{s.position && ` (${s.position})`}</li>
                ))}
              </ul>
              {isManager && <p className="mt-2 text-xs text-slate-500">If someone did work but forgot to clock in, add a missed entry on the Time entries tab.</p>}
            </div>
          )}
        </>
      )}
    </div>
  );
}
