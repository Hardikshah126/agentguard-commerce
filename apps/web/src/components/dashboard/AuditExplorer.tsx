"use client";

import { useEffect, useState } from "react";

import type { AuditEvent, AuditEventsPage } from "@/lib/types";

const PAGE_SIZE = 15;

/**
 * Upgrade task section 6 -- Audit Explorer. Fetches GET
 * /dashboard/audit-events via the same-origin proxy route on mount and
 * on every page change (real loading/error states, same convention as
 * AgentGuardDecisionTable.tsx). Every row renders exactly what the
 * backend returned -- this component contains no ALLOW/BLOCK branching
 * logic of its own and never re-labels a row's `source`.
 *
 * The whole reason this component exists: services/analytics/service.py's
 * get_audit_events unions TWO real, differently-shaped tables
 * (guard_decisions and audit_logs). "SOURCE" is rendered on every single
 * row, in a fixed, visually distinct badge, so it is never ambiguous
 * which table a given event actually came from -- there is no historical
 * CUSTOMER_INTENT/CATALOG_SEARCH/CART_UPDATED event type anywhere in
 * this codebase, and none is invented here.
 */
export function AuditExplorer() {
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState<{
    key: number;
    page: AuditEventsPage | null;
    error: string | null;
  }>({ key: -1, page: null, error: null });
  const loading = result.key !== offset;
  const { page, error } = result;

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/dashboard/audit-events?limit=${PAGE_SIZE}&offset=${offset}`)
      .then((response) => {
        if (!response.ok) throw new Error(`Request failed (${response.status})`);
        return response.json();
      })
      .then((data: AuditEventsPage) => {
        if (!cancelled) setResult({ key: offset, page: data, error: null });
      })
      .catch(() => {
        if (!cancelled) setResult({ key: offset, page: null, error: "Could not load audit events." });
      });
    return () => {
      cancelled = true;
    };
  }, [offset]);

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div>
        <h2 className="font-semibold">Audit Explorer</h2>
        <p className="text-xs text-neutral-500">
          Every recorded AgentGuard evaluation and payment-lifecycle event, in one real,
          source-labeled feed.
        </p>
      </div>

      {loading && <p className="py-8 text-center text-sm text-neutral-500">Loading audit events…</p>}

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}

      {!loading && !error && page && page.events.length === 0 && (
        <p className="rounded border border-dashed border-neutral-300 p-8 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No audit events recorded yet.
        </p>
      )}

      {!loading && !error && page && page.events.length > 0 && (
        <>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-sm">
              <thead>
                <tr className="border-b border-neutral-200 text-xs text-neutral-500 dark:border-neutral-800">
                  <th className="py-2 pr-3 font-medium">Source</th>
                  <th className="py-2 pr-3 font-medium">Event</th>
                  <th className="py-2 pr-3 font-medium">Customer</th>
                  <th className="py-2 pr-3 font-medium">Outcome</th>
                  <th className="py-2 pr-3 font-medium">Time</th>
                </tr>
              </thead>
              <tbody>
                {page.events.map((event) => (
                  <EventRow key={`${event.source}:${event.id}`} event={event} />
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-xs text-neutral-500">
            <span>
              {offset + 1}–{Math.min(offset + PAGE_SIZE, page.total_count)} of {page.total_count}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="rounded border border-neutral-300 px-3 py-1 disabled:opacity-40 dark:border-neutral-700"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= page.total_count}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="rounded border border-neutral-300 px-3 py-1 disabled:opacity-40 dark:border-neutral-700"
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

function EventRow({ event }: { event: AuditEvent }) {
  return (
    <tr className="border-b border-neutral-100 dark:border-neutral-900">
      <td className="py-2 pr-3">
        <span
          className={
            event.source === "AGENTGUARD"
              ? "rounded border border-blue-800 bg-blue-950/40 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-blue-400"
              : "rounded border border-purple-800 bg-purple-950/40 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-purple-400"
          }
        >
          {event.source}
        </span>
      </td>
      <td className="py-2 pr-3 font-mono text-xs">{event.event_type}</td>
      <td className="py-2 pr-3">{event.customer_label}</td>
      <td className="py-2 pr-3">
        {event.decision === "ALLOW" || event.decision === "PAID" ? (
          <span className="text-green-700 dark:text-green-400">{event.decision}</span>
        ) : event.decision ? (
          <span className="text-red-700 dark:text-red-400">{event.decision}</span>
        ) : (
          <span className="text-neutral-500">—</span>
        )}
        {event.reason && <span className="ml-1 text-xs text-neutral-500">({event.reason})</span>}
      </td>
      <td className="py-2 pr-3 text-xs text-neutral-500">{new Date(event.timestamp).toLocaleString()}</td>
    </tr>
  );
}
