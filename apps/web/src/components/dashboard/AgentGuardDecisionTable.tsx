"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { CHECK_LABELS, CHECK_ORDER } from "@/lib/agentGuardChecks";
import { formatPaiseAsRupees } from "@/lib/format";
import type { AgentGuardDecision, DecisionsPage } from "@/lib/types";

const PAGE_SIZE = 10;

/**
 * Day 11 spec sections 8-9. Fetches GET /dashboard/decisions via the
 * same-origin proxy route on mount and on every sort/page change, so
 * loading/error states reflect a real async operation. Clicking a row
 * opens a details drawer using ONLY the already-fetched row object --
 * no second request, no re-evaluation, matching "the UI must display the
 * stored decision" (section 9) exactly: this component contains no
 * import of, or call to, services/agentguard/evaluate.py (it cannot; it's
 * TypeScript), and the checks/reasons rendered below are exactly what
 * GET /dashboard/decisions returned, unmodified.
 */
export function AgentGuardDecisionTable() {
  const [sort, setSort] = useState<"created_at_desc" | "created_at_asc">("created_at_desc");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<AgentGuardDecision | null>(null);

  // `result.key` records which (sort, offset) pair `result.page`/`error`
  // actually reflects -- `loading` is then a plain derived comparison
  // against the CURRENT (sort, offset), computed during render, never a
  // separate state variable set synchronously inside the effect below
  // (React's react-hooks/set-state-in-effect rule flags that pattern; this
  // key-comparison approach also makes "stale response wins the race"
  // structurally impossible, on top of the `cancelled` flag already doing
  // that job).
  const currentKey = `${sort}:${offset}`;
  const [result, setResult] = useState<{
    key: string;
    page: DecisionsPage | null;
    error: string | null;
  }>({ key: "", page: null, error: null });
  const loading = result.key !== currentKey;
  const { page, error } = result;

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/dashboard/decisions?limit=${PAGE_SIZE}&offset=${offset}&sort=${sort}`)
      .then((response) => {
        if (!response.ok) throw new Error(`Request failed (${response.status})`);
        return response.json();
      })
      .then((data: DecisionsPage) => {
        if (!cancelled) setResult({ key: currentKey, page: data, error: null });
      })
      .catch(() => {
        if (!cancelled) {
          setResult({ key: currentKey, page: null, error: "Could not load AgentGuard decisions." });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [sort, offset, currentKey]);

  function toggleSort() {
    setOffset(0);
    setSort((current) => (current === "created_at_desc" ? "created_at_asc" : "created_at_desc"));
  }

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">AgentGuard Decisions</h2>
        <button
          type="button"
          onClick={toggleSort}
          className="rounded border border-neutral-300 px-3 py-1 text-xs dark:border-neutral-700"
        >
          {sort === "created_at_desc" ? "Newest first ↓" : "Oldest first ↑"}
        </button>
      </div>

      {loading && <p className="py-8 text-center text-sm text-neutral-500">Loading decisions…</p>}

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}

      {!loading && !error && page && page.decisions.length === 0 && (
        <p className="rounded border border-dashed border-neutral-300 p-8 text-center text-sm text-neutral-500 dark:border-neutral-700">
          No AgentGuard decisions recorded yet.
        </p>
      )}

      {!loading && !error && page && page.decisions.length > 0 && (
        <>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] text-left text-sm">
              <thead>
                <tr className="border-b border-neutral-200 text-xs text-neutral-500 dark:border-neutral-800">
                  <th className="py-2 pr-3 font-medium">Customer</th>
                  <th className="py-2 pr-3 font-medium">Requested</th>
                  <th className="py-2 pr-3 font-medium">Expected</th>
                  <th className="py-2 pr-3 font-medium">Difference</th>
                  <th className="py-2 pr-3 font-medium">Decision</th>
                </tr>
              </thead>
              <tbody>
                {page.decisions.map((decision) => (
                  <tr
                    key={decision.id}
                    onClick={() => setSelected(decision)}
                    className="cursor-pointer border-b border-neutral-100 hover:bg-neutral-50 dark:border-neutral-900 dark:hover:bg-neutral-900"
                  >
                    <td className="py-2 pr-3">{decision.customer_label}</td>
                    <td className="py-2 pr-3 font-mono">
                      {decision.requested_amount_paise !== null
                        ? formatPaiseAsRupees(decision.requested_amount_paise)
                        : "—"}
                    </td>
                    <td className="py-2 pr-3 font-mono">
                      {formatPaiseAsRupees(decision.authoritative_amount_paise)}
                    </td>
                    <td className="py-2 pr-3 font-mono">
                      {decision.difference_paise !== null
                        ? formatPaiseAsRupees(decision.difference_paise)
                        : "—"}
                    </td>
                    <td className="py-2 pr-3">
                      {decision.decision === "ALLOW" ? (
                        <span className="text-green-700 dark:text-green-400">🟢 ALLOW</span>
                      ) : (
                        <span className="text-red-700 dark:text-red-400">🔴 BLOCK</span>
                      )}
                    </td>
                  </tr>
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

      {selected && <DecisionDetails decision={selected} onClose={() => setSelected(null)} />}
    </section>
  );
}

function DecisionDetails({
  decision, onClose,
}: {
  decision: AgentGuardDecision;
  onClose: () => void;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-lg overflow-y-auto rounded-lg border border-neutral-200 bg-white p-5 dark:border-neutral-800 dark:bg-neutral-950"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h3 className="font-semibold">Decision Details</h3>
          <button type="button" onClick={onClose} className="text-sm text-neutral-500">
            Close
          </button>
        </div>

        <div className="mb-4 flex flex-col gap-1 text-sm">
          <Row
            label="Decision"
            value={
              decision.decision === "ALLOW" ? (
                <span className="text-green-700 dark:text-green-400">🟢 ALLOW</span>
              ) : (
                <span className="text-red-700 dark:text-red-400">🔴 BLOCK</span>
              )
            }
          />
          <Row label="Expected Amount" value={formatPaiseAsRupees(decision.authoritative_amount_paise)} />
          <Row
            label="Requested Amount"
            value={
              decision.requested_amount_paise !== null
                ? formatPaiseAsRupees(decision.requested_amount_paise)
                : "—"
            }
          />
          <Row
            label="Difference"
            value={
              decision.difference_paise !== null ? formatPaiseAsRupees(decision.difference_paise) : "—"
            }
          />
          <Row label="Cart Version" value={String(decision.cart_version)} />
          <Row label="Idempotency Key" value={<span className="font-mono text-xs">{decision.idempotency_key}</span>} />
          <Row label="Timestamp" value={new Date(decision.created_at).toLocaleString()} />
        </div>

        {decision.order_id && (
          <Link
            href={`/dashboard/orders/${decision.order_id}`}
            className="mb-4 block rounded border border-neutral-300 px-3 py-2 text-center text-sm font-medium text-neutral-900 hover:bg-neutral-50 dark:border-neutral-700 dark:text-neutral-100 dark:hover:bg-neutral-900"
          >
            View Order Investigation →
          </Link>
        )}

        <div className="rounded border border-neutral-200 p-3 dark:border-neutral-800">
          <p className="mb-2 font-medium text-sm">AgentGuard Checks</p>
          <ul className="flex flex-col gap-1 text-sm">
            {CHECK_ORDER.map((name) => (
              <li key={name} className="flex items-center justify-between gap-3">
                <span className="text-neutral-500">{CHECK_LABELS[name]}</span>
                <span
                  className={
                    decision.checks[name] === "PASS"
                      ? "font-mono text-green-700 dark:text-green-400"
                      : "font-mono text-red-700 dark:text-red-400"
                  }
                >
                  {decision.checks[name] === "PASS" ? "✓ PASS" : "✗ FAIL"}
                </span>
              </li>
            ))}
          </ul>
          {decision.reasons.length > 0 && (
            <div className="mt-3 border-t border-neutral-200 pt-2 dark:border-neutral-800">
              <p className="mb-1 text-xs text-neutral-500">
                Recorded reasons (not attributed to a single check above -- see note below):
              </p>
              <ul className="list-inside list-disc text-sm text-neutral-700 dark:text-neutral-300">
                {decision.reasons.map((reason, i) => (
                  <li key={i}>{reason}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-neutral-500">{label}</span>
      <span>{value}</span>
    </div>
  );
}
