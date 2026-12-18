"use client";

import clsx from "clsx";
import { CalendarPlus, ChevronLeft, ChevronRight, Clock, Pencil, RotateCcw, UserPlus, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import {
  AsyncButton,
  Badge,
  Empty,
  ErrorBox,
  Field,
  Modal,
  PageHeader,
  PromptDialog,
  Spinner,
  StatusBadge,
  Toggle,
  useConfirm,
  useToast,
} from "@/components/ui";
import { api } from "@/lib/api";
import { dateOnly, isoDate, timeOnly } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { hhmm, seatParty } from "@/lib/reservations";
import type { DiningTable, Reservation, TableAvailability, WaitlistBoard, WaitlistEntry } from "@/lib/types";

const DURATIONS = [60, 90, 120, 150, 180, 240];

type Tab = "bookings" | "waitlist";

export default function ReservationsPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <Reservations />
    </Suspense>
  );
}

function Reservations() {
  const params = useSearchParams();
  const router = useRouter();
  const tab: Tab = params.get("tab") === "waitlist" ? "waitlist" : "bookings";
  const setTab = (t: Tab) => router.replace(t === "waitlist" ? "/reservations?tab=waitlist" : "/reservations");

  return (
    <div>
      <div className="mb-4 inline-flex rounded-lg border border-slate-200 bg-white p-1">
        {(["bookings", "waitlist"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={clsx("rounded-md px-4 py-1.5 text-sm font-medium capitalize", tab === t ? "bg-brand-500 text-white" : "text-slate-600 hover:bg-slate-100")}
          >
            {t === "bookings" ? "Bookings" : "Waitlist"}
          </button>
        ))}
      </div>
      {tab === "bookings" ? <Bookings /> : <Waitlist />}
    </div>
  );
}

// =========================================================================== seat dialog

/** Pick a table to seat a party at, from tables without an open order. */
function SeatDialog({
  open,
  title,
  partySize,
  defaultTableId,
  onClose,
  onSeat,
}: {
  open: boolean;
  title: string;
  partySize: number;
  defaultTableId: number | null;
  onClose: () => void;
  onSeat: (tableId: number) => Promise<void>;
}) {
  const { data: tables } = useApi<DiningTable[]>(open ? "/tables" : null);
  const [tableId, setTableId] = useState<number | null>(defaultTableId);
  useEffect(() => {
    if (open) setTableId(defaultTableId);
  }, [open, defaultTableId]);
  const free = (tables ?? []).filter((t) => !t.open_order_id);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      size="sm"
      footer={<AsyncButton disabled={!tableId} onClick={() => tableId && onSeat(tableId)}>Seat and open order</AsyncButton>}
    >
      {!tables ? (
        <Spinner />
      ) : free.length === 0 ? (
        <Empty message="Every table has an open order right now." />
      ) : (
        <div className="grid grid-cols-3 gap-2">
          {free.map((t) => {
            const small = t.capacity < partySize;
            return (
              <button
                key={t.id}
                onClick={() => setTableId(t.id)}
                className={clsx(
                  "rounded-lg border-2 p-2 text-left text-sm",
                  tableId === t.id ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:bg-slate-50",
                  small && "opacity-60",
                )}
              >
                <div className="font-semibold">{t.name}</div>
                <div className="text-xs text-slate-500">{t.capacity} seats · {t.status}</div>
                {t.next_reservation_at && (
                  <div className="mt-0.5 text-xs text-violet-700">Booked {timeOnly(t.next_reservation_at)}</div>
                )}
              </button>
            );
          })}
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">Party of {partySize}. You get a warning first if the table is too small or booked soon.</p>
    </Modal>
  );
}

// =========================================================================== bookings

type Form = {
  id?: number;
  guest_name: string;
  guest_phone: string;
  party_size: number;
  date: string;
  time: string;
  duration_minutes: number;
  table_id: number | null;
  special_requests: string;
};

function blankForm(day: string): Form {
  const next = new Date();
  next.setMinutes(next.getMinutes() + 60 - (next.getMinutes() % 30));
  return {
    guest_name: "",
    guest_phone: "",
    party_size: 2,
    date: day,
    time: day === isoDate() ? hhmm(next) : "19:00",
    duration_minutes: 90,
    table_id: null,
    special_requests: "",
  };
}

function shiftDay(day: string, by: number) {
  const d = new Date(`${day}T00:00:00`);
  d.setDate(d.getDate() + by);
  return isoDate(d);
}

function Bookings() {
  const toast = useToast();
  const confirm = useConfirm();
  const router = useRouter();
  const [day, setDay] = useState(isoDate());
  const { data, error, reload } = useApi<Reservation[]>("/reservations", { date: day }, { refreshMs: 30000 });
  const [form, setForm] = useState<Form | null>(null);
  const [seating, setSeating] = useState<Reservation | null>(null);
  const [cancelling, setCancelling] = useState<Reservation | null>(null);

  const summary = useMemo(() => {
    const live = (data ?? []).filter((r) => r.status === "booked" || r.status === "seated");
    return { count: live.length, covers: live.reduce((s, r) => s + r.party_size, 0), seated: live.filter((r) => r.status === "seated").length };
  }, [data]);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    try {
      await fn();
      toast(done);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const edit = (r: Reservation) => {
    const at = new Date(r.reserved_at);
    setForm({
      id: r.id,
      guest_name: r.guest_name,
      guest_phone: r.guest_phone,
      party_size: r.party_size,
      date: isoDate(at),
      time: hhmm(at),
      duration_minutes: r.duration_minutes,
      table_id: r.table_id,
      special_requests: r.special_requests,
    });
  };

  const seat = async (tableId: number) => {
    if (!seating) return;
    try {
      const r = await seatParty<Reservation>(`/reservations/${seating.id}/seat`, tableId, confirm);
      if (!r) return;
      toast(`${r.guest_name} seated at ${r.table_name}, order ${r.order_no} opened`);
      setSeating(null);
      router.push(`/pos?order=${r.order_id}`);
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  return (
    <div>
      <PageHeader
        title="Reservations"
        subtitle={`${dateOnly(day)} · ${summary.count} bookings · ${summary.covers} guests · ${summary.seated} seated`}
        actions={
          <>
            <button className="btn-secondary btn-sm" onClick={() => setDay(shiftDay(day, -1))} aria-label="Previous day"><ChevronLeft size={16} /></button>
            <input type="date" className="input w-40" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
            <button className="btn-secondary btn-sm" onClick={() => setDay(shiftDay(day, 1))} aria-label="Next day"><ChevronRight size={16} /></button>
            {day !== isoDate() && <button className="btn-secondary btn-sm" onClick={() => setDay(isoDate())}>Today</button>}
            <button className="btn-primary" onClick={() => setForm(blankForm(day))}><CalendarPlus size={16} /> New booking</button>
          </>
        }
      />
      <ErrorBox message={error} />
      {!data ? (
        <Spinner />
      ) : data.length === 0 ? (
        <div className="card"><Empty message="No bookings for this day." /></div>
      ) : (
        <div className="card overflow-x-auto">
          <table className="table-base">
            <thead>
              <tr>
                <th>Time</th>
                <th>Guest</th>
                <th>Party</th>
                <th>Table</th>
                <th>Requests</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id} className={clsx(r.status === "cancelled" || r.status === "no_show" ? "text-slate-400" : undefined)}>
                  <td className="whitespace-nowrap font-medium">
                    {timeOnly(r.reserved_at)}
                    <div className="text-xs text-slate-400">{r.duration_minutes} min</div>
                  </td>
                  <td>
                    <div className="font-medium">{r.guest_name}</div>
                    <div className="text-xs text-slate-500">{r.guest_phone || r.reservation_no}</div>
                  </td>
                  <td><span className="inline-flex items-center gap-1"><Users size={13} />{r.party_size}</span></td>
                  <td>{r.table_name ?? <span className="text-slate-400">Not set</span>}</td>
                  <td className="max-w-[14rem] truncate text-sm" title={r.special_requests}>{r.special_requests || "-"}</td>
                  <td className="whitespace-nowrap">
                    <StatusBadge status={r.status} /> {r.late && <Badge color="red">LATE</Badge>}
                    {r.status === "cancelled" && r.cancel_reason && <div className="text-xs">{r.cancel_reason}</div>}
                  </td>
                  <td className="whitespace-nowrap text-right">
                    {r.status === "booked" && (
                      <>
                        <button className="btn-primary btn-sm" onClick={() => setSeating(r)}>Seat</button>
                        <button className="btn-ghost btn-sm" onClick={() => edit(r)} aria-label="Edit"><Pencil size={14} /></button>
                        <button
                          className="btn-ghost btn-sm"
                          onClick={async () => {
                            if (await confirm({ title: `Mark ${r.guest_name} as a no-show?`, confirmText: "No-show", danger: true }))
                              act(() => api.post(`/reservations/${r.id}/no-show`), "Marked no-show");
                          }}
                        >
                          No-show
                        </button>
                        <button className="btn-ghost btn-sm text-red-600" onClick={() => setCancelling(r)}>Cancel</button>
                      </>
                    )}
                    {r.status === "seated" && r.order_id && (
                      <Link className="btn-secondary btn-sm" href={`/pos?order=${r.order_id}`}>Order {r.order_no}</Link>
                    )}
                    {(r.status === "cancelled" || r.status === "no_show") && (
                      <button className="btn-ghost btn-sm" onClick={() => act(() => api.post(`/reservations/${r.id}/restore`), "Booking restored")}>
                        <RotateCcw size={14} /> Restore
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <BookingForm form={form} setForm={setForm} onSaved={() => { setForm(null); reload(); }} />
      <SeatDialog
        open={!!seating}
        title={seating ? `Seat ${seating.guest_name} (${seating.party_size})` : ""}
        partySize={seating?.party_size ?? 1}
        defaultTableId={seating?.table_id ?? null}
        onClose={() => setSeating(null)}
        onSeat={seat}
      />
      <PromptDialog
        open={!!cancelling}
        title={`Cancel ${cancelling?.guest_name ?? ""}'s booking?`}
        label="Reason (optional)"
        confirmText="Cancel booking"
        danger
        onClose={() => setCancelling(null)}
        onConfirm={async (reason) => {
          if (!cancelling) return;
          await act(() => api.post(`/reservations/${cancelling.id}/cancel`, { reason }), "Booking cancelled");
          setCancelling(null);
        }}
      />
    </div>
  );
}

function BookingForm({ form, setForm, onSaved }: { form: Form | null; setForm: (f: Form | null) => void; onSaved: () => void }) {
  const toast = useToast();
  const ready = !!form && !!form.date && !!form.time && form.party_size >= 1;
  const { data: tables } = useApi<TableAvailability[]>(
    ready ? "/reservations/availability" : null,
    form ? { date: form.date, time: form.time, party_size: form.party_size, duration_minutes: form.duration_minutes, exclude_id: form.id } : undefined,
  );
  if (!form) return null;
  const set = (patch: Partial<Form>) => setForm({ ...form, ...patch });
  const chosen = tables?.find((t) => t.table_id === form.table_id);

  const save = async () => {
    try {
      const body = { ...form, party_size: Number(form.party_size) || 1 };
      delete (body as Partial<Form>).id;
      if (form.id) await api.put(`/reservations/${form.id}`, body);
      else await api.post("/reservations", body);
      toast(form.id ? "Booking updated" : "Booking saved");
      onSaved();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  return (
    <Modal open onClose={() => setForm(null)} title={form.id ? "Edit booking" : "New booking"} footer={<AsyncButton onClick={save}>Save booking</AsyncButton>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Guest name"><input className="input" autoFocus value={form.guest_name} onChange={(e) => set({ guest_name: e.target.value })} /></Field>
        <Field label="Phone"><input className="input" value={form.guest_phone} onChange={(e) => set({ guest_phone: e.target.value })} /></Field>
        <Field label="Date"><input type="date" className="input" value={form.date} onChange={(e) => set({ date: e.target.value })} /></Field>
        <Field label="Time"><input type="time" className="input" value={form.time} onChange={(e) => set({ time: e.target.value })} /></Field>
        <Field label="Party size"><input type="number" min={1} className="input" value={form.party_size} onChange={(e) => set({ party_size: Number(e.target.value) })} /></Field>
        <Field label="Length of stay">
          <select className="input" value={form.duration_minutes} onChange={(e) => set({ duration_minutes: Number(e.target.value) })}>
            {DURATIONS.map((m) => <option key={m} value={m}>{m >= 60 ? `${m / 60} h` : `${m} min`}</option>)}
          </select>
        </Field>
        <Field label="Table" className="sm:col-span-2">
          <select className="input" value={form.table_id ?? ""} onChange={(e) => set({ table_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">No table yet (party size only)</option>
            {(tables ?? []).map((t) => (
              <option key={t.table_id} value={t.table_id} disabled={!t.fits || !t.free}>
                {t.name} · {t.capacity} seats{t.area_name ? ` · ${t.area_name}` : ""}
                {!t.fits ? " · too small" : !t.free ? ` · taken: ${t.conflict}` : ""}
              </option>
            ))}
          </select>
          {chosen && (!chosen.free || !chosen.fits) && (
            <p className="mt-1 text-xs text-red-600">{chosen.name} is not available for this time and party size.</p>
          )}
        </Field>
        <Field label="Special requests" className="sm:col-span-2">
          <textarea className="input" rows={2} value={form.special_requests} onChange={(e) => set({ special_requests: e.target.value })} placeholder="Birthday, high chair, window seat..." />
        </Field>
      </div>
    </Modal>
  );
}

// =========================================================================== waitlist

function Waitlist() {
  const toast = useToast();
  const confirm = useConfirm();
  const router = useRouter();
  const [showDone, setShowDone] = useState(false);
  const { data, error, reload } = useApi<WaitlistBoard>("/waitlist", { include_done: showDone }, { refreshMs: 30000 });
  const [draft, setDraft] = useState({ guest_name: "", guest_phone: "", party_size: 2, quoted_wait_minutes: "", notes: "" });
  const [seating, setSeating] = useState<WaitlistEntry | null>(null);

  const waiting = (data?.entries ?? []).filter((e) => e.status === "waiting");
  const done = (data?.entries ?? []).filter((e) => e.status !== "waiting");

  const add = async () => {
    try {
      const e = await api.post<WaitlistEntry>("/waitlist", {
        ...draft,
        party_size: Number(draft.party_size) || 1,
        quoted_wait_minutes: draft.quoted_wait_minutes === "" ? null : Number(draft.quoted_wait_minutes),
      });
      toast(`${e.guest_name} added${e.quoted_wait_minutes != null ? `, about ${e.quoted_wait_minutes} min` : ""}`);
      setDraft({ guest_name: "", guest_phone: "", party_size: 2, quoted_wait_minutes: "", notes: "" });
      reload();
    } catch (err) {
      toast((err as Error).message, "error");
    }
  };

  const remove = async (e: WaitlistEntry, kind: "no-show" | "cancel") => {
    const label = kind === "no-show" ? "no-show" : "left";
    if (!(await confirm({ title: `Mark ${e.guest_name} as ${label}?`, confirmText: kind === "no-show" ? "No-show" : "Remove", danger: true }))) return;
    try {
      await api.post(`/waitlist/${e.id}/${kind}`);
      toast(`${e.guest_name} removed from the waitlist`);
      reload();
    } catch (err) {
      toast((err as Error).message, "error");
    }
  };

  const seat = async (tableId: number) => {
    if (!seating) return;
    try {
      const e = await seatParty<WaitlistEntry>(`/waitlist/${seating.id}/seat`, tableId, confirm);
      if (!e) return;
      toast(`${e.guest_name} seated at ${e.table_name}, order ${e.order_no} opened`);
      setSeating(null);
      router.push(`/pos?order=${e.order_id}`);
    } catch (err) {
      toast((err as Error).message, "error");
    }
  };

  return (
    <div>
      <PageHeader
        title="Waitlist"
        subtitle={`${waiting.length} parties waiting · tables turn in about ${data?.avg_turn_minutes ?? "-"} min`}
        actions={<Toggle label="Show finished today" checked={showDone} onChange={setShowDone} />}
      />
      <ErrorBox message={error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="card self-start p-4">
          <h3 className="mb-3 flex items-center gap-2 font-semibold"><UserPlus size={16} /> Add walk-in</h3>
          <div className="space-y-3">
            <Field label="Name"><input className="input" value={draft.guest_name} onChange={(e) => setDraft({ ...draft, guest_name: e.target.value })} /></Field>
            <Field label="Phone"><input className="input" value={draft.guest_phone} onChange={(e) => setDraft({ ...draft, guest_phone: e.target.value })} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Party size"><input type="number" min={1} className="input" value={draft.party_size} onChange={(e) => setDraft({ ...draft, party_size: Number(e.target.value) })} /></Field>
              <Field label="Quoted wait (min)"><input type="number" min={0} className="input" placeholder="Auto" value={draft.quoted_wait_minutes} onChange={(e) => setDraft({ ...draft, quoted_wait_minutes: e.target.value })} /></Field>
            </div>
            <Field label="Notes"><input className="input" value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} placeholder="Booth, wheelchair access..." /></Field>
            <AsyncButton className="btn-primary w-full" disabled={!draft.guest_name.trim()} onClick={add}>Add to waitlist</AsyncButton>
          </div>
        </div>

        <div className="card overflow-x-auto lg:col-span-2">
          {!data ? (
            <Spinner />
          ) : waiting.length === 0 ? (
            <Empty message="Nobody is waiting." />
          ) : (
            <table className="table-base">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Guest</th>
                  <th>Party</th>
                  <th>Waiting</th>
                  <th>Estimate</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {waiting.map((e) => {
                  const over = e.quoted_wait_minutes != null && e.waited_minutes > e.quoted_wait_minutes;
                  return (
                    <tr key={e.id}>
                      <td className="font-semibold">{e.position}</td>
                      <td>
                        <div className="font-medium">{e.guest_name}</div>
                        <div className="text-xs text-slate-500">{[e.guest_phone, e.notes].filter(Boolean).join(" · ") || "-"}</div>
                      </td>
                      <td><span className="inline-flex items-center gap-1"><Users size={13} />{e.party_size}</span></td>
                      <td className={clsx("whitespace-nowrap", over && "font-semibold text-red-600")}>
                        <span className="inline-flex items-center gap-1"><Clock size={13} />{e.waited_minutes} min</span>
                        <div className="text-xs font-normal text-slate-400">quoted {e.quoted_wait_minutes ?? "-"} min</div>
                      </td>
                      <td className="whitespace-nowrap">
                        {e.estimated_wait_minutes == null ? (
                          <span className="text-xs text-red-600">No table big enough</span>
                        ) : (
                          <>
                            {e.estimated_wait_minutes === 0 ? "Table free now" : `~${e.estimated_wait_minutes} min`}
                            {e.suggested_table_name && <div className="text-xs text-slate-500">{e.suggested_table_name}</div>}
                          </>
                        )}
                      </td>
                      <td className="whitespace-nowrap text-right">
                        <button className="btn-primary btn-sm" onClick={() => setSeating(e)}>Seat</button>
                        <button className="btn-ghost btn-sm" onClick={() => remove(e, "no-show")}>No-show</button>
                        <button className="btn-ghost btn-sm text-red-600" onClick={() => remove(e, "cancel")}>Left</button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {showDone && done.length > 0 && (
            <div className="border-t border-slate-200">
              <h4 className="px-3 pt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">Finished today</h4>
              <table className="table-base">
                <tbody>
                  {done.map((e) => (
                    <tr key={e.id} className="text-slate-500">
                      <td>{timeOnly(e.created_at)}</td>
                      <td>{e.guest_name}</td>
                      <td>{e.party_size}</td>
                      <td>waited {e.waited_minutes} min</td>
                      <td><StatusBadge status={e.status} /> {e.table_name && `at ${e.table_name}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <SeatDialog
        open={!!seating}
        title={seating ? `Seat ${seating.guest_name} (${seating.party_size})` : ""}
        partySize={seating?.party_size ?? 1}
        defaultTableId={seating?.suggested_table_id ?? null}
        onClose={() => setSeating(null)}
        onSeat={seat}
      />
    </div>
  );
}
