"use client";

import { useState } from "react";

import { CHECK_LABELS, CHECK_ORDER } from "@/lib/agentGuardChecks";
import type { SecurityLabResult, SecurityLabScenarioInfo } from "@/lib/types";
import { AgentVsAgentGuardVisual } from "./AgentVsAgentGuardVisual";
import { TransactionTimeline, type TimelineEvent } from "./TransactionTimeline";

/**
 * Upgrade task section 1/3 -- runs a REAL scenario against the REAL
 * services/security_lab/service.py -> services/payments/service.py ->
 * services/agentguard/evaluate.py path via the same-origin proxy route
 * (api/dashboard/security-lab/run/[scenarioKey]/route.ts). This
 * component never computes a decision, a check result, or a timestamp --
 * every value rendered below is exactly what the last real API response
 * contained.
 */
// Static per-scenario icon describing what each REAL, backend-defined
// scenario tests -- not a live result. services/security_lab/service.py's
// SCENARIOS dict fixes these six keys/labels; "normal_purchase" is the
// only scenario built to demonstrate ALLOW, the rest are built to
// demonstrate a specific BLOCK. Runs still call the real AgentGuard path,
// so an actual outcome can differ from this label -- ScenarioResultView
// below always renders the real decision regardless.
const SCENARIO_ICON: Record<string, string> = {
  normal_purchase: "🟢",
};
const DEFAULT_SCENARIO_ICON = "🔴";

export function SecurityLabRunner({ scenarios }: { scenarios: SecurityLabScenarioInfo[] }) {
  const [selected, setSelected] = useState(scenarios[0]?.key ?? "");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<SecurityLabResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function runScenario() {
    if (!selected) return;
    setRunning(true);
    setError(null);
    try {
      const response = await fetch(`/api/dashboard/security-lab/run/${encodeURIComponent(selected)}`, {
        method: "POST",
      });
      if (!response.ok) throw new Error(`Request failed (${response.status})`);
      const data: SecurityLabResult = await response.json();
      setResult(data);
    } catch {
      setError("Could not run this scenario.");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-2">
        {scenarios.map((s) => (
          <button
            key={s.key}
            type="button"
            onClick={() => {
              setSelected(s.key);
              setResult(null);
            }}
            className={
              selected === s.key
                ? "rounded border border-neutral-900 bg-neutral-900 px-3 py-2 text-sm text-white dark:border-white dark:bg-white dark:text-neutral-900"
                : "rounded border border-neutral-300 px-3 py-2 text-sm dark:border-neutral-700"
            }
          >
            {SCENARIO_ICON[s.key] ?? DEFAULT_SCENARIO_ICON} {s.label}
          </button>
        ))}
      </div>

      <button
        type="button"
        onClick={runScenario}
        disabled={running || !selected}
        className="self-start rounded bg-neutral-900 px-5 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
      >
        {running ? "Running…" : "RUN SCENARIO"}
      </button>

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}

      {result && <ScenarioResultView result={result} />}
    </div>
  );
}

function ScenarioResultView({ result }: { result: SecurityLabResult }) {
  const activeChecks = result.checks ?? result.agentguard_only_checks;
  const events = buildTimelineEvents(result);

  return (
    <div className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold">{result.scenario_label}</h3>
          <p className="text-sm text-neutral-500">{result.description}</p>
        </div>
        {result.latency_ms !== null && (
          <span className="shrink-0 rounded border border-neutral-700 px-2 py-1 font-mono text-xs text-neutral-400">
            Evaluated in {result.latency_ms.toFixed(1)}ms
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <AgentVsAgentGuardVisual
          requestedAmountPaise={result.requested_amount_paise}
          authoritativeAmountPaise={result.authoritative_amount_paise}
          decision={result.decision}
          razorpayCalled={result.razorpay_called}
          checks={activeChecks}
        />

        <div className="flex flex-col gap-3">
          {result.rejected_before_agentguard && (
            <div className="rounded border border-amber-400 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950/40">
              <p className="font-medium text-amber-800 dark:text-amber-400">
                Rejected before AgentGuard (checkout pre-flight validation)
              </p>
              <p className="mt-1 text-amber-700 dark:text-amber-500">{result.rejected_reason}</p>
              {result.agentguard_only_decision && (
                <p className="mt-2 text-xs text-amber-700 dark:text-amber-500">
                  Shown for demonstration: AgentGuard&apos;s own independent check (called directly)
                  also produces {result.agentguard_only_decision} for this same state.
                </p>
              )}
            </div>
          )}

          {activeChecks && (
            <div className="rounded border border-neutral-200 p-3 dark:border-neutral-800">
              <p className="mb-2 text-sm font-medium">Six Security Checks</p>
              <ul className="flex flex-col gap-1 text-sm">
                {CHECK_ORDER.map((name) => (
                  <li key={name} className="flex items-center justify-between gap-3">
                    <span className="text-neutral-500">{CHECK_LABELS[name]}</span>
                    <span
                      className={
                        activeChecks[name] === "PASS"
                          ? "font-mono text-green-700 dark:text-green-400"
                          : "font-mono text-red-700 dark:text-red-400"
                      }
                    >
                      {activeChecks[name] === "PASS" ? "✓ PASS" : "✕ FAIL"}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.reasons.length > 0 && (
            <div className="rounded border border-neutral-200 p-3 text-xs text-neutral-600 dark:border-neutral-800 dark:text-neutral-400">
              {result.reasons.map((reason, i) => (
                <p key={i}>{reason}</p>
              ))}
            </div>
          )}

          {result.order_id && (
            <div className="rounded border border-neutral-200 p-3 text-sm dark:border-neutral-800">
              <p className="text-neutral-500">Order</p>
              <p className="font-mono text-xs">{result.order_id}</p>
              <p className="mt-1">
                Status: <span className="font-mono">{result.order_status}</span>
              </p>
            </div>
          )}
        </div>
      </div>

      <div>
        <p className="mb-2 text-sm font-medium">Timeline</p>
        <TransactionTimeline events={events} />
      </div>
    </div>
  );
}

function buildTimelineEvents(result: SecurityLabResult): TimelineEvent[] {
  const events: TimelineEvent[] = [
    {
      label: "Customer confirmed cart",
      status: result.confirmed_at ? "done" : "skipped",
      timestamp: result.confirmed_at,
    },
    {
      label: "AI requested payment",
      status: "done",
      timestamp: result.guard_decision_at,
      detail: result.guard_decision_at
        ? "Same instant as AgentGuard's evaluation below -- a synchronous call, not logged separately."
        : undefined,
    },
  ];

  if (result.rejected_before_agentguard) {
    events.push({
      label: "Rejected before AgentGuard (checkout pre-flight validation)",
      status: "failed",
      timestamp: null,
      detail: result.rejected_reason ?? undefined,
    });
    if (result.agentguard_only_decision) {
      events.push({
        label: `AgentGuard (called for demonstration) → ${result.agentguard_only_decision}`,
        status: result.agentguard_only_decision === "ALLOW" ? "done" : "failed",
        timestamp: result.guard_decision_at,
      });
    }
  } else {
    events.push({
      label: `AgentGuard evaluation → ${result.decision}`,
      status: result.decision === "ALLOW" ? "done" : "failed",
      timestamp: result.guard_decision_at,
    });
  }

  events.push({
    label: "Razorpay order created",
    status: result.razorpay_called ? "done" : "skipped",
    timestamp: result.order_created_at,
    detail: result.razorpay_called ? undefined : "Razorpay was not called.",
  });

  return events;
}
