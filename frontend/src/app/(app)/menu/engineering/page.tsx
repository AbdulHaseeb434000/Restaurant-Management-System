"use client";

import clsx from "clsx";
import { Bot, ExternalLink, Loader2, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import {
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { Badge, Empty, ErrorBox, Field, PageHeader, Spinner, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dateOnly, dateTime, daysAgo, isoDate, money, qty } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { MenuCategory } from "@/lib/types";

// ------------------------------------------------------------------ types (only used on this screen)

type DishClass = "star" | "plowhorse" | "puzzle" | "dog";

interface DishRow {
  menu_item_id: number;
  item: string;
  category: string;
  price: number;
  cost: number;
  qty_sold: number;
  revenue: number;
  pending_proposal: string | null;
  food_cost_pct: number;
  contribution_margin: number;
  total_contribution: number;
  menu_mix_pct: number;
  popular: boolean;
  profitable: boolean;
  class: DishClass | null;
  class_label: string;
}

interface Unplaced {
  menu_item_id: number;
  item: string;
  category: string;
  price: number;
  qty_sold: number;
  why: string;
}

interface Analysis {
  date_from: string;
  date_to: string;
  days: number;
  category_id: number | null;
  category_name: string;
  dishes_analysed: number;
  portions_sold: number;
  revenue: number;
  total_contribution: number;
  popularity_threshold_pct: number;
  average_contribution_margin: number | null;
  counts: Record<DishClass, number>;
  items: DishRow[];
  unclassified: Unplaced[];
  method: string;
  class_labels: Record<DishClass, string>;
  class_hints: Record<DishClass, string>;
  agent: { configured: boolean; can_run: boolean };
}

interface Recommendation {
  menu_item_id: number;
  item: string;
  class: DishClass | null;
  class_label: string;
  action: string;
  action_label: string;
  note: string;
  proposal_no: string;
}

interface Run {
  id: number;
  at: string | null;
  requested_by_name: string | null;
  status: "ok" | "error";
  error: string;
  date_from: string;
  date_to: string;
  category_id: number | null;
  category_name: string;
  summary: string;
  recommendations: Recommendation[];
  proposals: { id: number; proposal_no: string; title: string }[];
  dropped: number;
}

const CLASSES: DishClass[] = ["star", "plowhorse", "puzzle", "dog"];
const CLASS_STYLE: Record<DishClass, { badge: "green" | "blue" | "purple" | "red"; box: string; dot: string }> = {
  star: { badge: "green", box: "border-emerald-200 bg-emerald-50", dot: "#059669" },
  plowhorse: { badge: "blue", box: "border-sky-200 bg-sky-50", dot: "#0284c7" },
  puzzle: { badge: "purple", box: "border-violet-200 bg-violet-50", dot: "#7c3aed" },
  dog: { badge: "red", box: "border-red-200 bg-red-50", dot: "#dc2626" },
};
const QUADRANT_SUB: Record<DishClass, string> = {
  star: "Popular, high margin",
  plowhorse: "Popular, lower margin",
  puzzle: "Less popular, high margin",
  dog: "Less popular, lower margin",
};
const PRESETS = [7, 30, 90];

// ------------------------------------------------------------------ page

export default function MenuEngineeringPage() {
  const { can } = useAuth();
  const [dateFrom, setDateFrom] = useState(daysAgo(29));
  const [dateTo, setDateTo] = useState(isoDate());
  const [category, setCategory] = useState<number | "all">("all");
  const { data: categories } = useApi<MenuCategory[]>("/menu/categories");
  const params = { date_from: dateFrom, date_to: dateTo, category_id: category === "all" ? undefined : category };
  const analysis = useApi<Analysis>("/menu-engineering", params);
  const latest = useApi<{ run: Run | null }>("/menu-engineering/latest");
  const a = analysis.data;

  const preset = (days: number) => {
    setDateFrom(daysAgo(days - 1));
    setDateTo(isoDate());
  };

  return (
    <div>
      <PageHeader
        title="Menu Engineering"
        subtitle="Which dishes sell and which earn, from recipe costs and sales. The AI explains it and suggests what to do; nothing changes until you approve it."
      />

      <div className="card mb-4 flex flex-wrap items-end gap-3 p-4">
        <Field label="From">
          <input type="date" className="input" value={dateFrom} max={dateTo} onChange={(e) => e.target.value && setDateFrom(e.target.value)} />
        </Field>
        <Field label="To">
          <input type="date" className="input" value={dateTo} min={dateFrom} onChange={(e) => e.target.value && setDateTo(e.target.value)} />
        </Field>
        <div className="flex gap-1">
          {PRESETS.map((d) => (
            <button key={d} className="btn-secondary btn-sm" onClick={() => preset(d)}>
              Last {d} days
            </button>
          ))}
        </div>
        <Field label="Category">
          <select className="input" value={category} onChange={(e) => setCategory(e.target.value === "all" ? "all" : Number(e.target.value))}>
            <option value="all">Whole menu</option>
            {(categories ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </Field>
        <p className="w-full text-xs text-slate-500">
          Tip: one category at a time gives the fairest picture. Breads and drinks always earn less per plate than mains, so on the whole menu they look like steady sellers.
        </p>
      </div>

      <ErrorBox message={analysis.error} />
      {!a ? (
        analysis.error ? null : <Spinner />
      ) : (
        <>
          <Summary a={a} />
          {a.portions_sold === 0 ? (
            <div className="card mb-4">
              <Empty message="No costed dish sold in this period, so there is nothing to place yet. Pick another period or category." />
            </div>
          ) : (
            <>
              <Quadrants a={a} />
              <MatrixChart a={a} />
            </>
          )}
          <AgentPanel
            a={a}
            run={latest.data?.run ?? null}
            canRun={a.agent.can_run && can("ai.price_change")}
            onDone={(run) => {
              latest.setData({ run });
              analysis.reload();
            }}
          />
          <DishTable a={a} />
          {a.unclassified.length > 0 && <Unclassified rows={a.unclassified} />}
          <p className="mt-3 text-xs text-slate-500">{a.method}</p>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ pieces

function Summary({ a }: { a: Analysis }) {
  const tiles = [
    { label: "Dishes placed", value: String(a.dishes_analysed) },
    { label: "Portions sold", value: qty(a.portions_sold) },
    { label: "Total margin", value: money(a.total_contribution) },
    { label: "Average margin per portion", value: a.average_contribution_margin == null ? "-" : money(a.average_contribution_margin) },
    { label: "Popular from", value: `${a.popularity_threshold_pct}% of portions` },
  ];
  return (
    <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5">
      {tiles.map((t) => (
        <div key={t.label} className="card p-3">
          <div className="text-xs text-slate-500">{t.label}</div>
          <div className="mt-1 text-lg font-semibold text-slate-900">{t.value}</div>
        </div>
      ))}
    </div>
  );
}

function Quadrants({ a }: { a: Analysis }) {
  // laid out like the classic matrix: margin up, popularity right
  const order: DishClass[] = ["puzzle", "star", "dog", "plowhorse"];
  return (
    <div className="mb-4 grid gap-3 md:grid-cols-2">
      {order.map((c) => {
        const dishes = a.items.filter((r) => r.class === c);
        return (
          <div key={c} className={clsx("rounded-xl border p-4", CLASS_STYLE[c].box)}>
            <div className="flex items-center justify-between">
              <div>
                <div className="font-semibold text-slate-900">
                  {a.class_labels[c]} <span className="font-normal text-slate-500">({dishes.length})</span>
                </div>
                <div className="text-xs text-slate-500">{QUADRANT_SUB[c]}</div>
              </div>
              <Badge color={CLASS_STYLE[c].badge}>{a.class_labels[c]}</Badge>
            </div>
            <p className="mt-2 text-sm text-slate-700">{a.class_hints[c]}</p>
            <div className="mt-2 flex flex-wrap gap-1">
              {dishes.length === 0 ? (
                <span className="text-xs text-slate-400">None</span>
              ) : (
                dishes.map((d) => (
                  <span key={d.menu_item_id} className="rounded-full bg-white px-2 py-0.5 text-xs text-slate-700 shadow-sm">
                    {d.item}
                  </span>
                ))
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function MatrixChart({ a }: { a: Analysis }) {
  const placed = a.items.filter((r) => r.class);
  return (
    <div className="card mb-4 p-4">
      <div className="mb-2 text-sm font-semibold text-slate-900">Popularity against margin</div>
      <div className="h-80">
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 10, right: 20, bottom: 20, left: 10 }}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis type="number" dataKey="menu_mix_pct" name="Menu mix" unit="%" label={{ value: "Share of portions sold (%)", position: "insideBottom", offset: -10 }} />
            <YAxis type="number" dataKey="contribution_margin" name="Margin per portion" width={80} />
            <ZAxis range={[80, 80]} />
            <ReferenceLine x={a.popularity_threshold_pct} stroke="#94a3b8" strokeDasharray="4 4" />
            {a.average_contribution_margin != null && <ReferenceLine y={a.average_contribution_margin} stroke="#94a3b8" strokeDasharray="4 4" />}
            <Tooltip
              cursor={{ strokeDasharray: "3 3" }}
              content={({ payload }) => {
                const d = payload?.[0]?.payload as DishRow | undefined;
                if (!d) return null;
                return (
                  <div className="rounded-lg border border-slate-200 bg-white p-2 text-xs shadow">
                    <div className="font-semibold">{d.item}</div>
                    <div>{d.class_label}</div>
                    <div>
                      {qty(d.qty_sold)} sold ({d.menu_mix_pct}%), margin {money(d.contribution_margin)}
                    </div>
                  </div>
                );
              }}
            />
            {CLASSES.map((c) => (
              <Scatter key={c} name={a.class_labels[c]} data={placed.filter((r) => r.class === c)} fill={CLASS_STYLE[c].dot} />
            ))}
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      <p className="mt-1 text-xs text-slate-500">
        Dashed lines: popular from {a.popularity_threshold_pct}% of portions; average margin{" "}
        {a.average_contribution_margin == null ? "-" : money(a.average_contribution_margin)} per portion.
      </p>
    </div>
  );
}

function AgentPanel({ a, run, canRun, onDone }: { a: Analysis; run: Run | null; canRun: boolean; onDone: (r: Run) => void }) {
  const toast = useToast();
  const [request, setRequest] = useState("");
  const [running, setRunning] = useState(false);

  const go = async () => {
    setRunning(true);
    try {
      const res = await api.post<{ run: Run; proposals: unknown[] }>("/menu-engineering/run", {
        date_from: a.date_from,
        date_to: a.date_to,
        category_id: a.category_id,
        request,
      });
      onDone(res.run);
      const n = res.proposals.length;
      toast(n ? `Write-up ready, with ${n} price suggestion${n > 1 ? "s" : ""} on AI Approvals` : "Write-up ready");
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setRunning(false);
    }
  };

  const samePeriod = run && run.date_from === a.date_from && run.date_to === a.date_to && (run.category_id ?? null) === (a.category_id ?? null);

  return (
    <div className="card mb-4 p-4">
      <div className="flex items-center gap-2">
        <Sparkles size={18} className="text-brand-600" />
        <div className="font-semibold text-slate-900">Menu Engineering Agent</div>
      </div>
      {!a.agent.configured ? (
        <p className="mt-2 text-sm text-amber-800">
          The AI is switched off: add your AI provider&apos;s key to the server&apos;s <code className="rounded bg-amber-100 px-1">.env</code> as{" "}
          <code className="rounded bg-amber-100 px-1">OPENAI_API_KEY</code> and restart the backend. The analysis above still works.
        </p>
      ) : !canRun ? (
        <p className="mt-2 text-sm text-slate-500">Only people who decide menu price changes can run the agent.</p>
      ) : (
        <>
          <p className="mt-1 text-sm text-slate-500">
            It explains this period&apos;s results and suggests actions. Price ideas go to AI Approvals; dropping or reworking a dish stays a suggestion.
          </p>
          <div className="mt-3 flex gap-2">
            <input
              className="input"
              placeholder="Optional, e.g. we can't change biryani prices this month"
              value={request}
              maxLength={1000}
              onChange={(e) => setRequest(e.target.value)}
              disabled={running}
            />
            <button className="btn-primary shrink-0" disabled={running || a.portions_sold === 0} onClick={go}>
              {running ? <Loader2 size={16} className="animate-spin" /> : <Bot size={16} />}
              {running ? "Working…" : "Run the agent"}
            </button>
          </div>
        </>
      )}
      {run && <WriteUp run={run} samePeriod={!!samePeriod} />}
    </div>
  );
}

function WriteUp({ run, samePeriod }: { run: Run; samePeriod: boolean }) {
  const scope = run.category_name || "whole menu";
  return (
    <div className="mt-4 border-t border-slate-100 pt-3 text-sm">
      <div className="mb-2 text-xs text-slate-500">
        Last run {dateTime(run.at)}
        {run.requested_by_name ? ` by ${run.requested_by_name}` : ""}, for the {scope}, {dateOnly(run.date_from)} to {dateOnly(run.date_to)}.
        {!samePeriod && " That is a different period or category from the one shown above."}
      </div>
      {run.status === "error" ? (
        <ErrorBox message={run.error} />
      ) : (
        <>
          {run.summary && <p className="whitespace-pre-wrap text-slate-700">{run.summary}</p>}
          {run.recommendations.length > 0 && (
            <ul className="mt-3 space-y-2">
              {run.recommendations.map((r) => (
                <li key={r.menu_item_id} className="rounded-lg border border-slate-100 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-900">{r.item}</span>
                    {r.class && <Badge color={CLASS_STYLE[r.class].badge}>{r.class_label}</Badge>}
                    <Badge color="orange">{r.action_label}</Badge>
                    {r.proposal_no && (
                      <Link href="/approvals" className="inline-flex items-center gap-1 text-xs font-medium text-brand-700 hover:underline">
                        {r.proposal_no} on AI Approvals <ExternalLink size={12} />
                      </Link>
                    )}
                  </div>
                  <p className="mt-1 text-slate-600">{r.note}</p>
                </li>
              ))}
            </ul>
          )}
          {run.dropped > 0 && (
            <p className="mt-2 text-xs text-slate-500">
              {run.dropped} suggestion{run.dropped > 1 ? "s were" : " was"} left out because its figures didn&apos;t match the data.
            </p>
          )}
        </>
      )}
    </div>
  );
}

function DishTable({ a }: { a: Analysis }) {
  if (a.items.length === 0) {
    return (
      <div className="card mb-4">
        <Empty message="No dishes with a recipe cost in this category yet." />
      </div>
    );
  }
  return (
    <div className="card mb-4 overflow-x-auto">
      <table className="table-base">
        <thead>
          <tr>
            <th>Dish</th>
            <th>Class</th>
            <th className="text-right">Sold</th>
            <th className="text-right">Mix %</th>
            <th className="text-right">Price</th>
            <th className="text-right">Cost</th>
            <th className="text-right">Food cost %</th>
            <th className="text-right">Margin</th>
            <th className="text-right">Total margin</th>
            <th className="text-right">Revenue</th>
          </tr>
        </thead>
        <tbody>
          {a.items.map((r) => (
            <tr key={r.menu_item_id}>
              <td>
                <div className="font-medium text-slate-900">{r.item}</div>
                <div className="text-xs text-slate-500">
                  {r.category}
                  {r.pending_proposal && (
                    <>
                      {" · "}
                      <Link href="/approvals" className="text-brand-700 hover:underline">
                        {r.pending_proposal} waiting
                      </Link>
                    </>
                  )}
                </div>
              </td>
              <td>{r.class ? <Badge color={CLASS_STYLE[r.class].badge}>{r.class_label}</Badge> : <Badge>{r.class_label}</Badge>}</td>
              <td className="text-right">{qty(r.qty_sold)}</td>
              <td className={clsx("text-right", r.popular && "font-semibold")}>{r.menu_mix_pct}%</td>
              <td className="text-right">{money(r.price, false)}</td>
              <td className="text-right">{money(r.cost, false)}</td>
              <td className="text-right">{r.food_cost_pct}%</td>
              <td className={clsx("text-right", r.profitable && "font-semibold")}>{money(r.contribution_margin, false)}</td>
              <td className="text-right">{money(r.total_contribution, false)}</td>
              <td className="text-right">{money(r.revenue, false)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Unclassified({ rows }: { rows: Unplaced[] }) {
  return (
    <div className="card p-4">
      <div className="mb-2 text-sm font-semibold text-slate-900">Not placed ({rows.length})</div>
      <ul className="space-y-1 text-sm">
        {rows.map((r) => (
          <li key={r.menu_item_id} className="flex flex-wrap gap-x-2">
            <span className="font-medium text-slate-800">{r.item}</span>
            <span className="text-slate-500">
              {r.category} · {qty(r.qty_sold)} sold · {r.why}
            </span>
            <Link href="/menu" className="text-brand-700 hover:underline">
              Open Menu
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
