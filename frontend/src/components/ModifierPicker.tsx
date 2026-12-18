"use client";

import clsx from "clsx";
import { Check } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { money } from "@/lib/format";
import type { MenuItem, ModifierGroup, ModifierOption, OrderItemModifier } from "@/lib/types";
import { ruleText } from "./ModifierGroupsEditor";
import { Modal, NumberStepper } from "./ui";

export interface PickedModifiers {
  option_ids: number[];
  /** Per-portion up-charge of the chosen options. */
  extra: number;
  /** Chosen options, for showing on the unsaved line. */
  labels: { group_name: string; option_name: string; price: number }[];
  notes: string;
  quantity: number;
}

/** Active groups offered with a menu item, in the item's order. */
export function groupsForItem(item: MenuItem, groups: ModifierGroup[] | null | undefined): ModifierGroup[] {
  const byId = new Map((groups ?? []).map((g) => [g.id, g]));
  return (item.modifier_group_ids ?? []).map((id) => byId.get(id)).filter((g): g is ModifierGroup => !!g && g.is_active);
}

/** POS popup: choose size, add-ons, spice level... for one item, plus an allergy / kitchen note. */
export default function ModifierPicker({
  item,
  groups,
  onClose,
  onAdd,
}: {
  item: MenuItem | null;
  groups: ModifierGroup[];
  onClose: () => void;
  onAdd: (picked: PickedModifiers) => void;
}) {
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [notes, setNotes] = useState("");
  const [quantity, setQuantity] = useState(1);

  useEffect(() => {
    // pre-select defaults that are available
    setChosen(new Set(groups.flatMap((g) => g.options.filter((o) => o.is_default && o.is_available).map((o) => o.id))));
    setNotes("");
    setQuantity(1);
  }, [item, groups]);

  const toggle = (g: ModifierGroup, o: ModifierOption) => {
    if (!o.is_available) return;
    setChosen((prev) => {
      const next = new Set(prev);
      if (next.has(o.id)) {
        next.delete(o.id);
        return next;
      }
      const inGroup = g.options.filter((x) => next.has(x.id));
      if (g.max_select === 1) inGroup.forEach((x) => next.delete(x.id)); // radio-style
      else if (g.max_select && inGroup.length >= g.max_select) return prev; // full
      next.add(o.id);
      return next;
    });
  };

  const problems = useMemo(
    () =>
      groups
        .map((g) => {
          const n = g.options.filter((o) => chosen.has(o.id)).length;
          return n < g.min_select || (g.max_select > 0 && n > g.max_select) ? `${g.name}: ${ruleText(g.min_select, g.max_select).toLowerCase()}` : null;
        })
        .filter((p): p is string => !!p),
    [groups, chosen],
  );

  const picked = groups.flatMap((g) => g.options.filter((o) => chosen.has(o.id)).map((o) => ({ g, o })));
  const extra = picked.reduce((s, { o }) => s + o.price, 0);
  const unit = (item?.price ?? 0) + extra;

  const add = () => {
    if (problems.length) return;
    onAdd({
      option_ids: picked.map(({ o }) => o.id),
      extra,
      labels: picked.map(({ g, o }) => ({ group_name: g.name, option_name: o.name, price: o.price })),
      notes: notes.trim(),
      quantity,
    });
  };

  return (
    <Modal
      open={!!item}
      onClose={onClose}
      title={item?.name ?? ""}
      size="md"
      footer={
        <div className="flex w-full items-center justify-between gap-2">
          <NumberStepper value={quantity} onChange={setQuantity} min={1} max={99} />
          <button className="btn-primary" disabled={problems.length > 0} onClick={add} title={problems.join("; ")}>
            Add · {money(unit * quantity)}
          </button>
        </div>
      }
    >
      <div className="space-y-4">
        {groups.map((g) => {
          const n = g.options.filter((o) => chosen.has(o.id)).length;
          const short = n < g.min_select;
          return (
            <div key={g.id}>
              <div className="mb-1.5 flex items-baseline justify-between">
                <div className="font-semibold">{g.name}</div>
                <div className={clsx("text-xs", short ? "font-semibold text-red-600" : "text-slate-500")}>{ruleText(g.min_select, g.max_select)}</div>
              </div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {g.options.map((o) => {
                  const on = chosen.has(o.id);
                  return (
                    <button
                      key={o.id}
                      type="button"
                      disabled={!o.is_available}
                      onClick={() => toggle(g, o)}
                      className={clsx(
                        "flex items-center justify-between gap-1 rounded-lg border px-3 py-2 text-left text-sm transition",
                        on ? "border-brand-500 bg-brand-50 font-medium text-brand-800" : "border-slate-200 hover:bg-slate-50",
                        !o.is_available && "cursor-not-allowed opacity-40 line-through",
                      )}
                    >
                      <span>
                        {o.name}
                        {o.price > 0 && <span className="block text-xs text-slate-500">+{money(o.price, false)}</span>}
                      </span>
                      {on && <Check size={16} className="shrink-0 text-brand-600" />}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
        <div>
          <div className="mb-1.5 font-semibold">Allergy / kitchen note</div>
          <input className="input" placeholder="e.g. nut allergy, no onions" value={notes} onChange={(e) => setNotes(e.target.value)} />
          <div className="mt-2 flex flex-wrap gap-1.5">
            {["Nut allergy", "Gluten free", "No onions", "Well done", "Pack separately"].map((n) => (
              <button key={n} type="button" className="btn-secondary btn-sm" onClick={() => setNotes((v) => (v ? `${v}, ${n}` : n))}>
                {n}
              </button>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  );
}

/** Small lines under an order item: "+ Large (100.00)", "+ Extra cheese". */
export function ModifierLines({
  modifiers,
  showPrice = false,
  className,
}: {
  modifiers: Pick<OrderItemModifier, "option_name" | "price">[] | undefined;
  showPrice?: boolean;
  className?: string;
}) {
  if (!modifiers?.length) return null;
  return (
    <span className={clsx("block text-xs", className)}>
      {modifiers.map((m, i) => (
        <span key={i} className="block">
          + {m.option_name}
          {showPrice && m.price > 0 ? ` (${money(m.price, false)})` : ""}
        </span>
      ))}
    </span>
  );
}
