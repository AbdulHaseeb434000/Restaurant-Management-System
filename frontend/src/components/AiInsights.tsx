"use client";

import clsx from "clsx";
import { AlertTriangle, Banknote, Boxes, Lightbulb, RefreshCw, Sparkles, TrendingUp, UserRound } from "lucide-react";
import Link from "next/link";
import { AsyncButton, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { dateOnly, timeOnly } from "@/lib/format";
import { useApi } from "@/lib/hooks";

interface InsightAction {
  key: string;
  label: string;
  href: string;
  verb: "do" | "open";
}

interface InsightCard {
  id: number;
  kind: "sales" | "stock" | "staff" | "cash" | "other";
  severity: "good" | "info" | "warning" | "critical";
  title: string;
  detail: string;
  action: InsightAction | null;
}

interface InsightRun {
  id: number;
  brief_date: string;
  trigger: "scheduled" | "manual";
  status: "running" | "ok" | "error";
  requested_by_name: string | null;
  headline: string;
  error: string;
  dropped: number;
  started_at: string | null;
  finished_at: string | null;
  insights: InsightCard[];
}

interface InsightsStatus {
  configured: boolean;
  enabled: boolean;
  schedule_time: string;
  today: string;
  running: boolean;
  latest: InsightRun | null;
  last_error: InsightRun | null;
}

const KIND_ICON = { sales: TrendingUp, stock: Boxes, staff: UserRound, cash: Banknote, other: Lightbulb };

const SEVERITY = {
  good: { box: "border-emerald-200 bg-emerald-50", icon: "text-emerald-600", label: "Good" },
  info: { box: "border-sky-200 bg-sky-50", icon: "text-sky-600", label: "FYI" },
  warning: { box: "border-amber-200 bg-amber-50", icon: "text-amber-600", label: "Needs a look" },
  critical: { box: "border-red-200 bg-red-50", icon: "text-red-600", label: "Urgent" },
};

function previousDay(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  d.setDate(d.getDate() - 1);
  return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "short" });
}

/** The AI morning brief on the dashboard (managers and admin, permission ai.insights). */
export default function AiInsights() {
  const toast = useToast();
  const { data, error, reload, setData } = useApi<InsightsStatus>("/insights", undefined, { refreshMs: 60000 });

  const refresh = async () => {
    try {
      setData(await api.post<InsightsStatus>("/insights/refresh"));
    } catch (e) {
      toast((e as Error).message, "error");
      reload();
    }
  };

  if (error) return null; // never let the brief break the dashboard
  if (!data) return null;

  const latest = data.latest;
  const isToday = latest?.brief_date === data.today;

  return (
    <div className="card mb-4 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-2 font-semibold">
            <Sparkles size={18} className="text-brand-600" /> AI Insights
          </h3>
          <p className="text-xs text-slate-500">
            {latest
              ? `Morning brief on ${previousDay(latest.brief_date)}${isToday ? "" : " (not today's)"} · ${
                  latest.trigger === "manual" ? `refreshed by ${latest.requested_by_name ?? "a manager"}` : "scheduled"
                } at ${timeOnly(latest.finished_at)}`
              : data.enabled
                ? `Runs every morning at ${data.schedule_time}.`
                : "The scheduled morning brief is off in Settings; you can still refresh it here."}
          </p>
        </div>
        {data.configured && (
          <AsyncButton className="btn-secondary" onClick={refresh} disabled={data.running}>
            <RefreshCw size={16} /> {data.running ? "Preparing..." : "Refresh"}
          </AsyncButton>
        )}
      </div>

      {!data.configured && (
        <p className="mt-3 rounded-lg bg-slate-50 p-3 text-sm text-slate-500">
          AI Insights are off because no AI provider is set up on the server. Everything else on the dashboard works as usual.
        </p>
      )}

      {data.last_error && (
        <p className="mt-3 flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-800">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <span>
            The {data.last_error.trigger} brief at {timeOnly(data.last_error.started_at)} on {dateOnly(data.last_error.started_at)} didn't
            finish: {data.last_error.error}
            {latest && " The last good brief is shown below."}
          </span>
        </p>
      )}

      {data.configured && !latest && !data.last_error && (
        <p className="mt-3 text-sm text-slate-500">
          {data.running ? "The brief is being prepared..." : "No brief yet. Press Refresh to get one now."}
        </p>
      )}

      {latest && (
        <>
          {latest.headline && <p className="mt-3 text-sm font-medium text-slate-700">{latest.headline}</p>}
          {latest.insights.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">Nothing needed attention.</p>
          ) : (
            <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {latest.insights.map((ins) => {
                const Icon = KIND_ICON[ins.kind] ?? Lightbulb;
                const sev = SEVERITY[ins.severity] ?? SEVERITY.info;
                return (
                  <div key={ins.id} className={clsx("flex flex-col rounded-lg border p-3", sev.box)}>
                    <div className="flex items-start gap-2">
                      <Icon size={18} className={clsx("mt-0.5 shrink-0", sev.icon)} />
                      <div className="min-w-0">
                        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{sev.label}</div>
                        <div className="font-medium leading-snug">{ins.title}</div>
                      </div>
                    </div>
                    <p className="mt-1.5 flex-1 text-sm text-slate-600">{ins.detail}</p>
                    {ins.action && (
                      <Link
                        href={ins.action.href}
                        className={clsx("mt-3 self-start", ins.action.verb === "do" ? "btn-primary" : "btn-secondary")}
                      >
                        {ins.action.label}
                      </Link>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          <p className="mt-3 text-xs text-slate-400">
            Written by AI from the app&apos;s reports; every figure is checked against them.
            {latest.dropped > 0 && ` ${latest.dropped} card${latest.dropped === 1 ? " was" : "s were"} left out because a figure couldn't be checked.`}
          </p>
        </>
      )}
    </div>
  );
}
