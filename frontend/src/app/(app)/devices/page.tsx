"use client";

import { Link2, Link2Off, Pencil, Plus, Printer, RefreshCw, Trash2, Zap } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { AsyncButton, Badge, Empty, ErrorBox, Field, Modal, PageHeader, Spinner, Toggle, useConfirm, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { dateTime, timeOnly } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Device, DeviceConnection, DeviceKind, DeviceStatus, KitchenStation, MenuCategory } from "@/lib/types";

const KINDS: { key: DeviceKind; label: string; hint: string }[] = [
  { key: "receipt_printer", label: "Receipt printer", hint: "Bills, receipts and shift reports at the counter. On the network, the first active one by name is used." },
  { key: "kitchen_printer", label: "Kitchen printer", hint: "Prints KOTs for its stations when orders are sent to the kitchen." },
  { key: "kds_screen", label: "KDS screen", hint: "A tablet or TV showing the Kitchen Display, paired with a code." },
  { key: "card_reader", label: "Card reader", hint: "Payment terminal. The app checks it is reachable; amounts are still keyed on the terminal." },
];
const CONNECTIONS: { key: DeviceConnection; label: string }[] = [
  { key: "network", label: "Network (IP address)" },
  { key: "usb", label: "USB (on a computer)" },
  { key: "bluetooth", label: "Bluetooth" },
  { key: "browser", label: "Browser print dialog" },
  { key: "standalone", label: "Standalone (not connected)" },
];
const STATUS: Record<DeviceStatus, { label: string; color: "green" | "red" | "gray" | "yellow" | "blue" }> = {
  online: { label: "Online", color: "green" },
  offline: { label: "Offline", color: "red" },
  unknown: { label: "Not checked", color: "gray" },
  not_paired: { label: "Not paired", color: "yellow" },
  not_monitored: { label: "Not monitored", color: "blue" },
  disabled: { label: "Switched off", color: "gray" },
};
const KITCHEN: DeviceKind[] = ["kitchen_printer", "kds_screen"];
const PRINTERS: DeviceKind[] = ["receipt_printer", "kitchen_printer"];

type DeviceForm = {
  id?: number;
  name: string;
  kind: DeviceKind;
  connection: DeviceConnection;
  host: string;
  port: string;
  paper_width: 58 | 80;
  copies: number;
  open_drawer: boolean;
  provider: string;
  terminal_id: string;
  notes: string;
  is_active: boolean;
  station_ids: number[];
};
type StationForm = { id?: number; name: string; sort_order: number; is_active: boolean; category_ids: number[] };

const NEW_DEVICE: DeviceForm = {
  name: "", kind: "kitchen_printer", connection: "network", host: "", port: "", paper_width: 80, copies: 1,
  open_drawer: false, provider: "", terminal_id: "", notes: "", is_active: true, station_ids: [],
};

export default function DevicesPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const { data: devices, error, setData: setDevices, reload } = useApi<Device[]>("/devices");
  const { data: stations, reload: reloadStations } = useApi<KitchenStation[]>("/stations");
  const { data: categories } = useApi<MenuCategory[]>("/menu/categories", { include_inactive: true });
  const [checking, setChecking] = useState(false);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [editDevice, setEditDevice] = useState<DeviceForm | null>(null);
  const [editStation, setEditStation] = useState<StationForm | null>(null);
  const [pairing, setPairing] = useState<{ device: Device; code: string; expires_at: string } | null>(null);

  // check network devices now and every 30 s while this page is open
  const check = useCallback(async () => {
    setChecking(true);
    try {
      setDevices(await api.post<Device[]>("/devices/check"));
      setCheckedAt(new Date());
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setChecking(false);
    }
  }, [setDevices, toast]);
  useEffect(() => {
    check();
    const t = setInterval(check, 30000);
    return () => clearInterval(t);
  }, [check]);

  // while a pairing code is shown, watch for the screen to claim it
  useEffect(() => {
    if (!pairing) return;
    const t = setInterval(async () => {
      const list = await api.get<Device[]>("/devices").catch(() => null);
      if (!list) return;
      setDevices(list);
      if (list.find((d) => d.id === pairing.device.id)?.paired) {
        toast(`${pairing.device.name} is paired`, "success");
        setPairing(null);
      }
    }, 3000);
    return () => clearInterval(t);
  }, [pairing, setDevices, toast]);

  const saveDevice = async () => {
    if (!editDevice) return;
    const { id, port, ...rest } = editDevice;
    const body = { ...rest, port: port.trim() ? Number(port) : null };
    try {
      if (id) await api.put(`/devices/${id}`, body);
      else await api.post("/devices", body);
      toast(id ? "Device saved" : "Device added", "success");
      setEditDevice(null);
      reload();
      reloadStations();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const remove = async (d: Device) => {
    if (!(await confirm({ title: `Delete ${d.name}?`, message: d.kind === "kds_screen" && d.paired ? "The screen will stop being paired and show every station." : undefined, confirmText: "Delete", danger: true }))) return;
    try {
      await api.del(`/devices/${d.id}`);
      reload();
      reloadStations();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const test = async (d: Device) => {
    try {
      const r = await api.post<{ ok: boolean; error: string; device: Device }>(`/devices/${d.id}/test`);
      setDevices((devices ?? []).map((x) => (x.id === d.id ? r.device : x)));
      if (r.ok) toast(PRINTERS.includes(d.kind) ? `Test page sent to ${d.name}` : `${d.name} is reachable`, "success");
      else toast(r.error, "error");
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const pair = async (d: Device) => {
    try {
      const r = await api.post<{ code: string; expires_at: string; device: Device }>(`/devices/${d.id}/pair`);
      setPairing({ device: r.device, code: r.code, expires_at: r.expires_at });
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const unpair = async (d: Device) => {
    if (!(await confirm({ title: `Unpair ${d.name}?`, message: "That screen will show every station until it is paired again.", confirmText: "Unpair", danger: true }))) return;
    try {
      await api.post(`/devices/${d.id}/unpair`);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const saveStation = async () => {
    if (!editStation) return;
    const { id, ...body } = editStation;
    try {
      if (id) await api.put(`/stations/${id}`, body);
      else await api.post("/stations", body);
      toast(id ? "Station saved" : "Station added", "success");
      setEditStation(null);
      reloadStations();
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const removeStation = async (s: KitchenStation) => {
    if (!(await confirm({ title: `Delete station ${s.name}?`, message: "Its categories will go to every kitchen printer and screen.", confirmText: "Delete", danger: true }))) return;
    try {
      await api.del(`/stations/${s.id}`);
      reloadStations();
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const stationOf = new Map<number, string>();
  (stations ?? []).forEach((s) => s.category_ids.forEach((c) => stationOf.set(c, s.name)));
  const unrouted = (categories ?? []).filter((c) => c.is_active && !stationOf.has(c.id));

  return (
    <div>
      <PageHeader
        title="Devices"
        subtitle="Printers, kitchen screens and card readers, and which kitchen station each menu category goes to."
        actions={
          <>
            <button className="btn-secondary" onClick={check} disabled={checking}>
              <RefreshCw size={16} className={checking ? "animate-spin" : ""} /> Check status
            </button>
            <button className="btn-primary" onClick={() => setEditDevice({ ...NEW_DEVICE })}>
              <Plus size={16} /> Add device
            </button>
          </>
        }
      />
      <ErrorBox message={error} />

      <div className="card mb-6 overflow-x-auto">
        {!devices ? (
          <Spinner />
        ) : devices.length === 0 ? (
          <Empty message="No devices yet. Add a kitchen printer or a KDS screen to start routing orders by station." />
        ) : (
          <table className="table-base">
            <thead>
              <tr>
                <th>Device</th>
                <th>Connection</th>
                <th>Stations</th>
                <th>Status</th>
                <th className="text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id} className={d.is_active ? "" : "opacity-60"}>
                  <td>
                    <div className="font-medium">{d.name}</div>
                    <div className="text-xs text-slate-500">
                      {d.kind_label}
                      {PRINTERS.includes(d.kind) && ` · ${d.paper_width} mm${d.copies > 1 ? ` · ${d.copies} copies` : ""}${d.open_drawer ? " · opens drawer" : ""}`}
                      {d.kind === "card_reader" && d.provider && ` · ${d.provider}${d.terminal_id ? ` (${d.terminal_id})` : ""}`}
                    </div>
                  </td>
                  <td className="text-sm">
                    {d.connection === "network" ? <span className="font-mono">{d.host}:{d.effective_port}</span> : d.connection_label}
                  </td>
                  <td className="text-sm">
                    {KITCHEN.includes(d.kind) ? (d.station_names.length ? d.station_names.join(", ") : <span className="text-slate-500">All stations</span>) : "-"}
                  </td>
                  <td>
                    <Badge color={STATUS[d.status].color}>{STATUS[d.status].label}</Badge>
                    <div className="mt-1 max-w-xs text-xs text-slate-500">
                      {d.status === "offline" && d.last_error ? <span className="text-red-600">{d.last_error}</span> : null}
                      {d.status !== "offline" && d.last_seen_at ? `Last seen ${dateTime(d.last_seen_at)}` : null}
                      {d.status === "not_monitored" && "The server can't see USB or Bluetooth devices."}
                      {d.status === "not_paired" && "Pair it to show only its stations."}
                    </div>
                  </td>
                  <td>
                    <div className="flex justify-end gap-1">
                      {d.connection === "network" && d.is_active && (
                        <AsyncButton className="btn-secondary btn-sm" onClick={() => test(d)} title={PRINTERS.includes(d.kind) ? "Print a test page" : "Check the connection"}>
                          {PRINTERS.includes(d.kind) ? <Printer size={14} /> : <Zap size={14} />} Test
                        </AsyncButton>
                      )}
                      {d.kind === "kds_screen" && d.is_active && (
                        d.paired ? (
                          <button className="btn-secondary btn-sm" onClick={() => unpair(d)}><Link2Off size={14} /> Unpair</button>
                        ) : (
                          <AsyncButton className="btn-primary btn-sm" onClick={() => pair(d)}><Link2 size={14} /> Pair</AsyncButton>
                        )
                      )}
                      <button className="btn-secondary btn-sm" onClick={() => setEditDevice(toForm(d))} title="Edit"><Pencil size={14} /></button>
                      <button className="btn-secondary btn-sm" onClick={() => remove(d)} title="Delete"><Trash2 size={14} /></button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {checkedAt && (
          <div className="border-t border-slate-100 px-4 py-2 text-xs text-slate-500">
            Network devices checked at {timeOnly(checkedAt.toISOString())}; checked again every 30 seconds while this page is open.
            KDS screens are online while they keep refreshing.
          </div>
        )}
      </div>

      <div className="mb-2 flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Kitchen stations</h2>
          <p className="text-sm text-slate-500">
            Each menu category is cooked at one station. Kitchen printers and KDS screens show only their stations; items in a
            category with no station go to every one of them.
          </p>
        </div>
        <button className="btn-secondary" onClick={() => setEditStation({ name: "", sort_order: (stations?.length ?? 0) + 1, is_active: true, category_ids: [] })}>
          <Plus size={16} /> Add station
        </button>
      </div>
      <div className="card overflow-x-auto">
        {!stations ? (
          <Spinner />
        ) : stations.length === 0 ? (
          <Empty message="No stations yet: every kitchen device gets every item." />
        ) : (
          <table className="table-base">
            <thead>
              <tr>
                <th>Station</th>
                <th>Menu categories</th>
                <th>Devices</th>
                <th className="text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {stations.map((s) => (
                <tr key={s.id} className={s.is_active ? "" : "opacity-60"}>
                  <td className="font-medium">{s.name}{!s.is_active && <span className="ml-2 text-xs text-slate-500">(off)</span>}</td>
                  <td className="text-sm">{s.category_names.length ? s.category_names.join(", ") : <span className="text-slate-500">None</span>}</td>
                  <td className="text-sm">{s.device_count}</td>
                  <td>
                    <div className="flex justify-end gap-1">
                      <button className="btn-secondary btn-sm" onClick={() => setEditStation({ id: s.id, name: s.name, sort_order: s.sort_order, is_active: s.is_active, category_ids: s.category_ids })} title="Edit"><Pencil size={14} /></button>
                      <button className="btn-secondary btn-sm" onClick={() => removeStation(s)} title="Delete"><Trash2 size={14} /></button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {stations && stations.length > 0 && unrouted.length > 0 && (
          <div className="border-t border-slate-100 px-4 py-2 text-xs text-amber-700">
            Not routed (go to every kitchen device): {unrouted.map((c) => c.name).join(", ")}
          </div>
        )}
      </div>

      <DeviceModal form={editDevice} setForm={setEditDevice} stations={stations ?? []} onSave={saveDevice} />
      <StationModal form={editStation} setForm={setEditStation} categories={categories ?? []} stationOf={stationOf} onSave={saveStation} />
      <Modal open={!!pairing} onClose={() => setPairing(null)} title={`Pair ${pairing?.device.name ?? ""}`} size="sm">
        {pairing && (
          <div className="text-center">
            <p className="text-sm text-slate-600">On the kitchen screen, sign in, open <b>Kitchen Display</b>, press <b>Pair this screen</b> and type:</p>
            <div className="my-4 font-mono text-5xl font-bold tracking-[0.3em] text-slate-900">{pairing.code}</div>
            <p className="text-xs text-slate-500">The code works once and expires at {timeOnly(pairing.expires_at)}. This window closes when the screen is paired.</p>
          </div>
        )}
      </Modal>
    </div>
  );
}

function toForm(d: Device): DeviceForm {
  return {
    id: d.id, name: d.name, kind: d.kind, connection: d.connection, host: d.host, port: d.port ? String(d.port) : "",
    paper_width: d.paper_width, copies: d.copies, open_drawer: d.open_drawer, provider: d.provider,
    terminal_id: d.terminal_id, notes: d.notes, is_active: d.is_active, station_ids: d.station_ids,
  };
}

function DeviceModal({ form, setForm, stations, onSave }: {
  form: DeviceForm | null;
  setForm: (f: DeviceForm | null) => void;
  stations: KitchenStation[];
  onSave: () => Promise<void>;
}) {
  if (!form) return <Modal open={false} onClose={() => setForm(null)} title=""><span /></Modal>;
  const set = (patch: Partial<DeviceForm>) => setForm({ ...form, ...patch });
  const isPrinter = PRINTERS.includes(form.kind);
  const kind = KINDS.find((k) => k.key === form.kind)!;
  const toggleStation = (id: number) =>
    set({ station_ids: form.station_ids.includes(id) ? form.station_ids.filter((x) => x !== id) : [...form.station_ids, id] });
  return (
    <Modal open onClose={() => setForm(null)} title={form.id ? `Edit ${form.name}` : "Add device"} size="lg" footer={<AsyncButton onClick={onSave}>Save</AsyncButton>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name">
          <input className="input" value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="e.g. Grill printer" autoFocus />
        </Field>
        <Field label="Type">
          <select
            className="input"
            value={form.kind}
            onChange={(e) => {
              const k = e.target.value as DeviceKind;
              set({ kind: k, connection: k === "kds_screen" ? "browser" : form.connection === "browser" && k !== "receipt_printer" ? "network" : form.connection });
            }}
          >
            {KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
          </select>
        </Field>
        <p className="text-xs text-slate-500 sm:col-span-2">{kind.hint}</p>
        {form.kind !== "kds_screen" && (
          <Field label="Connection">
            <select className="input" value={form.connection} onChange={(e) => set({ connection: e.target.value as DeviceConnection })}>
              {CONNECTIONS.filter((c) => c.key !== "browser" || isPrinter).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
            </select>
          </Field>
        )}
        {form.kind !== "kds_screen" && form.connection === "network" && (
          <div className="grid grid-cols-3 gap-2">
            <Field label="IP address or host" className="col-span-2">
              <input className="input font-mono" value={form.host} onChange={(e) => set({ host: e.target.value })} placeholder="192.168.1.50" />
            </Field>
            <Field label="Port">
              <input className="input font-mono" inputMode="numeric" value={form.port} onChange={(e) => set({ port: e.target.value.replace(/\D/g, "") })} placeholder={isPrinter ? "9100" : ""} />
            </Field>
          </div>
        )}
        {isPrinter && (
          <>
            <Field label="Paper width">
              <select className="input" value={form.paper_width} onChange={(e) => set({ paper_width: Number(e.target.value) as 58 | 80 })}>
                <option value={80}>80 mm</option>
                <option value={58}>58 mm</option>
              </select>
            </Field>
            <Field label="Copies">
              <input className="input" type="number" min={1} max={5} value={form.copies} onChange={(e) => set({ copies: Math.min(5, Math.max(1, Number(e.target.value) || 1)) })} />
            </Field>
          </>
        )}
        {form.kind === "receipt_printer" && (
          <div className="sm:col-span-2"><Toggle label="Open the cash drawer connected to this printer" checked={form.open_drawer} onChange={(v) => set({ open_drawer: v })} /></div>
        )}
        {form.kind === "card_reader" && (
          <>
            <Field label="Provider / bank">
              <input className="input" value={form.provider} onChange={(e) => set({ provider: e.target.value })} placeholder="e.g. HBL, Meezan, Verifone" />
            </Field>
            <Field label="Terminal ID">
              <input className="input font-mono" value={form.terminal_id} onChange={(e) => set({ terminal_id: e.target.value })} />
            </Field>
          </>
        )}
        {KITCHEN.includes(form.kind) && (
          <div className="sm:col-span-2">
            <label className="label">Stations</label>
            {stations.length === 0 ? (
              <p className="text-sm text-slate-500">No stations yet, so this device gets every item. Add stations below the device list.</p>
            ) : (
              <div className="flex flex-wrap gap-3">
                {stations.map((s) => <Toggle key={s.id} label={s.name} checked={form.station_ids.includes(s.id)} onChange={() => toggleStation(s.id)} />)}
              </div>
            )}
            <p className="mt-1 text-xs text-slate-500">None ticked = all stations. Items whose category has no station always come here too.</p>
          </div>
        )}
        <Field label="Notes" className="sm:col-span-2">
          <input className="input" value={form.notes} onChange={(e) => set({ notes: e.target.value })} placeholder="Where it is, model, who to call..." />
        </Field>
        <div className="sm:col-span-2"><Toggle label="In use (switch off to stop printing to it without deleting it)" checked={form.is_active} onChange={(v) => set({ is_active: v })} /></div>
      </div>
    </Modal>
  );
}

function StationModal({ form, setForm, categories, stationOf, onSave }: {
  form: StationForm | null;
  setForm: (f: StationForm | null) => void;
  categories: MenuCategory[];
  stationOf: Map<number, string>;
  onSave: () => Promise<void>;
}) {
  if (!form) return <Modal open={false} onClose={() => setForm(null)} title=""><span /></Modal>;
  const set = (patch: Partial<StationForm>) => setForm({ ...form, ...patch });
  const toggle = (id: number) =>
    set({ category_ids: form.category_ids.includes(id) ? form.category_ids.filter((x) => x !== id) : [...form.category_ids, id] });
  return (
    <Modal open onClose={() => setForm(null)} title={form.id ? `Edit ${form.name}` : "Add station"} footer={<AsyncButton onClick={onSave}>Save</AsyncButton>}>
      <div className="grid grid-cols-3 gap-3">
        <Field label="Name" className="col-span-2">
          <input className="input" value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="e.g. Grill, Tandoor, Bar" autoFocus />
        </Field>
        <Field label="Order">
          <input className="input" type="number" value={form.sort_order} onChange={(e) => set({ sort_order: Number(e.target.value) || 0 })} />
        </Field>
      </div>
      <label className="label mt-3">Menu categories cooked here</label>
      <div className="grid gap-2 sm:grid-cols-2">
        {categories.map((c) => {
          const elsewhere = stationOf.get(c.id);
          const mine = form.category_ids.includes(c.id);
          return (
            <label key={c.id} className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm hover:bg-slate-50">
              <input type="checkbox" className="h-4 w-4 rounded border-slate-300 text-brand-600" checked={mine} onChange={() => toggle(c.id)} />
              <span className="flex-1">{c.name}{!c.is_active && <span className="text-xs text-slate-400"> (inactive)</span>}</span>
              {elsewhere && elsewhere !== form.name && (
                <span className="text-xs text-slate-500">{mine ? `moves from ${elsewhere}` : elsewhere}</span>
              )}
            </label>
          );
        })}
      </div>
      <div className="mt-3"><Toggle label="Active (an inactive station's categories go to every kitchen device)" checked={form.is_active} onChange={(v) => set({ is_active: v })} /></div>
    </Modal>
  );
}
