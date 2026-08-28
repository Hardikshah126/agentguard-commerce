"use client";

import { useEffect, useState } from "react";

import { formatPaiseAsRupees } from "@/lib/format";
import type { RevenuePeriod } from "@/lib/types";

type GroupBy = "day" | "week" | "month";

const GROUP_BY_OPTIONS: { value: GroupBy; label: string }[] = [
  { value: "day", label: "Daily" },
  { value: "week", label: "Weekly" },
  { value: "month", label: "Monthly" },
];

/**
 * Day 11 spec section 10. Fetches GET /dashboard/revenue via the
 * same-origin proxy route (api/dashboard/revenue/route.ts) on mount and on
 * every Daily/Weekly/Monthly change -- never a hardcoded series. A small
 * hand-rolled inline SVG polyline, not a charting library: the Day 11 spec
 * asks to avoid a large charting dependency, and this project's only
 * existing frontend dependencies are next/react/tailwind (apps/web/
 * package.json) -- a few dozen lines of SVG covers "simple line chart with
 * axis labels" without adding a package at all, which is a smaller
 * footprint than even the lightest charting library. See the Day 11 final
 * report for this tradeoff spelled out.
 */
export function RevenueChart() {
  const [groupBy, setGroupBy] = useState<GroupBy>("day");

  // Same key-comparison pattern as AgentGuardDecisionTable -- `loading` is
  // derived by comparing the resolved result's groupBy against the current
  // one, never set synchronously inside the effect (react-hooks/
  // set-state-in-effect).
  const [result, setResult] = useState<{
    groupBy: GroupBy | null;
    series: RevenuePeriod[] | null;
    error: string | null;
  }>({ groupBy: null, series: null, error: null });
  const loading = result.groupBy !== groupBy;
  const { series, error } = result;

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/dashboard/revenue?group_by=${groupBy}`)
      .then((response) => {
        if (!response.ok) throw new Error(`Request failed (${response.status})`);
        return response.json();
      })
      .then((data: RevenuePeriod[]) => {
        if (!cancelled) setResult({ groupBy, series: data, error: null });
      })
      .catch(() => {
        if (!cancelled) setResult({ groupBy, series: null, error: "Could not load revenue data." });
      });
    return () => {
      cancelled = true;
    };
  }, [groupBy]);

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">Revenue</h2>
        <div className="flex gap-1">
          {GROUP_BY_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              onClick={() => setGroupBy(option.value)}
              className={
                groupBy === option.value
                  ? "rounded bg-neutral-900 px-3 py-1 text-xs text-white dark:bg-white dark:text-neutral-900"
                  : "rounded border border-neutral-300 px-3 py-1 text-xs dark:border-neutral-700"
              }
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      {loading && <p className="py-8 text-center text-sm text-neutral-500">Loading revenue…</p>}

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}

      {!loading && !error && series && series.length === 0 && (
        <p className="rounded border border-dashed border-neutral-300 p-8 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No revenue recorded yet for this period.
        </p>
      )}

      {!loading && !error && series && series.length > 0 && <RevenueSvg series={series} />}
    </section>
  );
}

function RevenueSvg({ series }: { series: RevenuePeriod[] }) {
  const width = 640;
  const height = 200;
  const padding = 32;
  const maxRevenue = Math.max(...series.map((p) => p.revenue_paise), 1);

  const points = series.map((p, i) => {
    const x =
      series.length === 1
        ? width / 2
        : padding + (i / (series.length - 1)) * (width - padding * 2);
    const y = height - padding - (p.revenue_paise / maxRevenue) * (height - padding * 2);
    return { x, y, period: p.period, revenue_paise: p.revenue_paise };
  });

  const path = points.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x},${pt.y}`).join(" ");

  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} className="min-w-[480px]" role="img" aria-label="Revenue over time">
        <line
          x1={padding} y1={height - padding} x2={width - padding} y2={height - padding}
          stroke="currentColor" strokeOpacity={0.2}
        />
        <path d={path} fill="none" stroke="currentColor" strokeWidth={2} className="text-neutral-900 dark:text-white" />
        {points.map((pt) => (
          <circle key={pt.period} cx={pt.x} cy={pt.y} r={3} className="fill-neutral-900 dark:fill-white" />
        ))}
        {points.map((pt, i) => {
          // Thin out labels on dense series so they don't overlap.
          const showLabel = points.length <= 8 || i % Math.ceil(points.length / 8) === 0;
          return showLabel ? (
            <text
              key={`${pt.period}-label`}
              x={pt.x}
              y={height - padding + 16}
              textAnchor="middle"
              className="fill-neutral-500 text-[9px]"
            >
              {pt.period.slice(5)}
            </text>
          ) : null;
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-500">
        {points.map((pt) => (
          <span key={pt.period}>
            {pt.period}: <span className="font-mono">{formatPaiseAsRupees(pt.revenue_paise)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
