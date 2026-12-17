"use client";

import clsx from "clsx";
import { ArrowDown, ArrowUp, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import { money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { InventoryItem, ModifierGroup } from "@/lib/types";
import { AsyncButton, Badge, Empty, Field, Modal, Spinner, Toggle, useConfirm, useToast } from "./ui";

interface OptionForm {
  id?: number;
  name: string;
  price: string;
  inventory_item_id: number | "";
  stock_qty: string;
  is_default: boolean;
  is_available: boolean;
}

interface GroupForm {
  id?: number;
  name: string;
  min_select: number;
  max_select: number;
  sort_order: number;
  is_active: boolean;
  options: OptionForm[];
}

const blankOption = (): OptionForm => ({ name: "", price: "0", inventory_item_id: "", stock_qty: "", is_default: false, is_available: true });

/** Words for a group's rule, e.g. "Pick exactly 1" or "Optional, up to 3". */
export function ruleText(min: number, max: number): string {
  if (max && min === max) return `Pick exactly ${min}`;
  if (min && max) return `Pick ${min} to ${max}`;
  if (min) return `Pick at least ${min}`;
  if (max) return `Optional, up to ${max}`;
  return "Optional, any number";
}

/** Create and edit modifier groups (Size, Add-ons, Spice level...) with their options and up-charges. */
export default function ModifierGroupsEditor({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { data: groups, reload } = useApi<ModifierGroup[]>(open ? "/menu/modifier-groups" : null, { include_inactive: true });
  const { data: inventory } = useApi<InventoryItem[]>(open ? "/inventory/items" : null);
  const [form, setForm] = useState<GroupForm | null>(null);

  const edit = (g?: ModifierGroup) =>
    setForm(
      g
        ? {
            id: g.id, name: g.name, min_select: g.min_select, max_select: g.max_select, sort_order: g.sort_order, is_active: g.is_active,
            options: g.options.map((o) => ({
              id: o.id, name: o.name, price: String(o.price), inventory_item_id: o.inventory_item_id ?? "",
              stock_qty: o.stock_qty ? String(o.stock_qty) : "", is_default: o.is_default, is_available: o.is_available,
            })),
          }
        : { name: "", min_select: 0, max_select: 1, sort_order: (groups?.length ?? 0) + 1, is_active: true, options: [blankOption(), blankOption()] },
    );

  const setOpt = (i: number, patch: Partial<OptionForm>) =>
    setForm((f) => (f ? { ...f, options: f.options.map((o, idx) => (idx === i ? { ...o, ...patch } : o)) } : f));
  const moveOpt = (i: number, d: number) =>
    setForm((f) => {
      if (!f) return f;
      const j = i + d;
      if (j < 0 || j >= f.options.length) return f;
      const opts = [...f.options];
      [opts[i], opts[j]] = [opts[j], opts[i]];
      return { ...f, options: opts };
    });

  const save = async () => {
    if (!form) return;
    const { id, ...body } = form;
    const payload = {
      ...body,
      options: body.options
        .filter((o) => o.name.trim())
        .map((o, i) => ({
          id: o.id, name: o.name.trim(), price: parseFloat(o.price) || 0,
          inventory_item_id: o.inventory_item_id === "" ? null : Number(o.inventory_item_id),
          stock_qty: o.inventory_item_id === "" ? 0 : parseFloat(o.stock_qty) || 0,
          is_default: o.is_default, is_available: o.is_available, sort_order: i,
        })),
    };
    try {
      if (id) await api.put(`/menu/modifier-groups/${id}`, payload);
      else await api.post("/menu/modifier-groups", payload);
      toast(`Modifier group ${payload.name} saved`);
      setForm(null);
      reload();
      onChanged();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const del = async (g: ModifierGroup) => {
    const ok = await confirm({
      title: `Delete ${g.name}?`,
      message: `It is removed from ${g.item_count} menu item(s). Past orders keep the options that were chosen.`,
      confirmText: "Delete", danger: true,
    });
    if (!ok) return;
    try {
      await api.del(`/menu/modifier-groups/${g.id}`);
      toast(`${g.name} deleted`);
      reload();
      onChanged();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  return (
    <>
      <Modal open={open && !form} onClose={onClose} title="Modifier groups" size="lg"
        footer={<button className="btn-primary" onClick={() => edit()}><Plus size={16} /> New group</button>}>
        <p className="mb-3 text-sm text-slate-500">
          Options guests choose with an item, such as size, add-ons or spice level. Attach groups to items in each item&apos;s edit form.
        </p>
        {!groups ? <Spinner /> : groups.length === 0 ? <Empty message="No modifier groups yet." /> : (
          <ul className="divide-y divide-slate-100">
            {groups.map((g) => (
              <li key={g.id} className={clsx("flex items-start gap-3 py-2.5", !g.is_active && "opacity-50")}>
                <div className="min-w-0 flex-1">
                  <div className="font-medium">
                    {g.name} {!g.is_active && <Badge color="red">INACTIVE</Badge>}
                  </div>
                  <div className="text-xs text-slate-500">
                    {ruleText(g.min_select, g.max_select)} · used on {g.item_count} item(s)
                  </div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {g.options.map((o) => (
                      <span key={o.id} className={clsx("rounded bg-slate-100 px-1.5 py-0.5 text-xs", !o.is_available && "line-through opacity-60")}>
                        {o.name}{o.price ? ` +${money(o.price, false)}` : ""}
                      </span>
                    ))}
                  </div>
                </div>
                <button className="btn-ghost btn-sm" onClick={() => edit(g)} aria-label="Edit group"><Pencil size={14} /></button>
                <button className="btn-ghost btn-sm text-red-600" onClick={() => del(g)} aria-label="Delete group"><Trash2 size={14} /></button>
              </li>
            ))}
          </ul>
        )}
      </Modal>

      <Modal open={open && !!form} onClose={() => setForm(null)} title={form?.id ? `Edit ${form.name}` : "New modifier group"} size="xl"
        footer={<><button className="btn-secondary" onClick={() => setForm(null)}>Back</button><AsyncButton onClick={save}>Save group</AsyncButton></>}>
        {form && (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-4">
              <Field label="Group name" className="sm:col-span-2">
                <input className="input" autoFocus placeholder="e.g. Size, Add-ons, Spice level" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </Field>
              <Field label="Must choose at least">
                <input className="input" type="number" min={0} value={form.min_select} onChange={(e) => setForm({ ...form, min_select: Math.max(0, Number(e.target.value)) })} />
              </Field>
              <Field label="Can choose at most (0 = any)">
                <input className="input" type="number" min={0} value={form.max_select} onChange={(e) => setForm({ ...form, max_select: Math.max(0, Number(e.target.value)) })} />
              </Field>
            </div>
            <div className="flex flex-wrap items-center gap-4 text-sm">
              <span className="text-slate-500">{ruleText(form.min_select, form.max_select)}</span>
              <Toggle label="Active" checked={form.is_active} onChange={(v) => setForm({ ...form, is_active: v })} />
            </div>
            <div className="overflow-x-auto">
              <table className="table-base">
                <thead>
                  <tr>
                    <th>Option</th><th className="w-28">Up-charge</th>
                    <th title="Recipe mode: ingredient taken from stock per portion">Uses ingredient (optional)</th>
                    <th className="w-24">Qty / portion</th><th>Pre-selected</th><th>Available</th><th />
                  </tr>
                </thead>
                <tbody>
                  {form.options.map((o, i) => {
                    const unit = o.inventory_item_id !== "" ? inventory?.find((x) => x.id === o.inventory_item_id)?.unit_name : "";
                    return (
                      <tr key={o.id ?? `new-${i}`}>
                        <td><input className="input" placeholder="e.g. Extra cheese" value={o.name} onChange={(e) => setOpt(i, { name: e.target.value })} /></td>
                        <td><input className="input" type="number" min={0} step="0.01" value={o.price} onChange={(e) => setOpt(i, { price: e.target.value })} /></td>
                        <td>
                          <select className="input" value={o.inventory_item_id} onChange={(e) => setOpt(i, { inventory_item_id: e.target.value ? Number(e.target.value) : "" })}>
                            <option value="">None</option>
                            {(inventory ?? []).map((inv) => <option key={inv.id} value={inv.id}>{inv.name}</option>)}
                          </select>
                        </td>
                        <td>
                          <div className="flex items-center gap-1">
                            <input className="input" type="number" min={0} step="0.001" disabled={o.inventory_item_id === ""} value={o.stock_qty} onChange={(e) => setOpt(i, { stock_qty: e.target.value })} />
                            {unit && <span className="text-xs text-slate-500">{unit}</span>}
                          </div>
                        </td>
                        <td><input type="checkbox" checked={o.is_default} onChange={(e) => setOpt(i, { is_default: e.target.checked })} aria-label="Pre-selected" /></td>
                        <td><input type="checkbox" checked={o.is_available} onChange={(e) => setOpt(i, { is_available: e.target.checked })} aria-label="Available" /></td>
                        <td className="whitespace-nowrap">
                          <button className="btn-ghost btn-sm px-1" onClick={() => moveOpt(i, -1)} aria-label="Move up"><ArrowUp size={13} /></button>
                          <button className="btn-ghost btn-sm px-1" onClick={() => moveOpt(i, 1)} aria-label="Move down"><ArrowDown size={13} /></button>
                          <button className="btn-ghost btn-sm px-1 text-red-600" onClick={() => setForm({ ...form, options: form.options.filter((_, idx) => idx !== i) })} aria-label="Remove option"><Trash2 size={13} /></button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <button className="btn-secondary btn-sm" onClick={() => setForm({ ...form, options: [...form.options, blankOption()] })}><Plus size={14} /> Add option</button>
            <p className="text-xs text-slate-500">
              The ingredient is only taken from stock when the inventory mode is set to recipe. Removing an option does not change past orders.
            </p>
          </div>
        )}
      </Modal>
    </>
  );
}
