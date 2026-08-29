"use client";

import { useState } from "react";

import { CHECK_LABELS, CHECK_ORDER } from "@/lib/agentGuardChecks";
import { formatPaiseAsRupees } from "@/lib/format";
import type { MachineCommerceResult } from "@/lib/types";
import { AgentVsAgentGuardVisual } from "./AgentVsAgentGuardVisual";
import { SecurityPosture } from "./SecurityPosture";

/**
 * Machine-facing commerce API upgrade, section 7/9 -- runs the REAL
 * deterministic "External AI Buyer" sequence via the same-origin proxy
 * route (api/dashboard/machine-commerce/run/route.ts), which itself drives
 * the real apps/api/routes/commerce.py end to end. Reuses
 * AgentVsAgentGuardVisual and SecurityPosture exactly as the Security Lab
 * does (section 9's explicit "do not create a second visualization")
 * rather than building a new checks display -- the same real `checks`
 * dict, `decision`, and amounts drive both surfaces.
 */
export function MachineCommerceRunner() {
  const [running, setRunning] = useState<"normal" | "attack" | null>(null);
  const [result, setResult] = useState<MachineCommerceResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(mode: "normal" | "attack") {
    setRunning(mode);
    setError(null);
    try {
      const response = await fetch("/api/dashboard/machine-commerce/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error ?? `Request failed (${response.status})`);
      setResult(data as MachineCommerceResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run the machine commerce demo.");
      setResult(null);
    } finally {
      setRunning(null);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => run("normal")}
          disabled={running !== null}
          className="rounded bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
        >
          {running === "normal" ? "Running…" : "🤖 Run Safe Purchase"}
        </button>
        <button
          type="button"
          onClick={() => run("attack")}
          disabled={running !== null}
          className="rounded border border-red-700 px-4 py-2 text-sm font-medium text-red-600 disabled:opacity-50 dark:text-red-400"
        >
          {running === "attack" ? "Running…" : "🔴 Run Manipulate Amount Attack"}
        </button>
      </div>

      {error && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
          {error}
        </p>
      )}

      {result && <MachineCommerceResultView result={result} />}
    </div>
  );
}

function MachineCommerceResultView({ result }: { result: MachineCommerceResult }) {
  return (
    <div className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
      <div>
        <p className="text-sm font-medium">
          🤖 External AI Buyer selected <span className="font-semibold">{result.product.name}</span>
        </p>
        <p className="text-xs text-neutral-500">
          Real cart <span className="font-mono">{result.cart_id}</span> · confirmed{" "}
          {formatPaiseAsRupees(result.confirmed_amount_paise)}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <AgentVsAgentGuardVisual
          requestedAmountPaise={result.requested_amount_paise}
          authoritativeAmountPaise={result.confirmed_amount_paise}
          decision={result.decision}
          razorpayCalled={result.razorpay_called}
          checks={result.checks}
        />

        <div className="flex flex-col gap-3">
          <SecurityPosture checks={result.checks} decision={result.decision} />

          <div className="rounded border border-neutral-200 p-3 dark:border-neutral-800">
            <p className="mb-2 text-sm font-medium">Six Security Checks</p>
            <ul className="flex flex-col gap-1 text-sm">
              {CHECK_ORDER.map((name) => (
                <li key={name} className="flex items-center justify-between gap-3">
                  <span className="text-neutral-500">{CHECK_LABELS[name]}</span>
                  <span
                    className={
                      result.checks[name] === "PASS"
                        ? "font-mono text-green-700 dark:text-green-400"
                        : "font-mono text-red-700 dark:text-red-400"
                    }
                  >
                    {result.checks[name] === "PASS" ? "✓ PASS" : "✕ FAIL"}
                  </span>
                </li>
              ))}
            </ul>
          </div>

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
            </div>
          )}
        </div>
      </div>

      <p className="text-center text-xs text-neutral-500">
        The interface changed. The security boundary didn&apos;t.
      </p>
    </div>
  );
}
