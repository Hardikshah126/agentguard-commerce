"use client";

import { useEffect, useState } from "react";

/**
 * Payment UX task, section 2/10: "Respect prefers-reduced-motion."
 * Used by PaymentPanel/AgentGuardCheckpoint to skip the step-by-step
 * checklist animation and the minimum-display-duration floor -- a
 * reduced-motion user sees a single static "Verifying..." state for
 * exactly as long as the real request takes, nothing added for polish.
 */
export function usePrefersReducedMotion(): boolean {
  // Lazy initializer: reads the real value during the first render (a
  // regular return value, not a setState call), so the effect below only
  // ever calls setState from the change-event callback -- never
  // synchronously at the top of the effect body (react-hooks/
  // set-state-in-effect; same fix already applied in the Day 11 dashboard
  // components for the same rule).
  const [reduced, setReduced] = useState(() =>
    typeof window === "undefined" ? false : window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => setReduced(query.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);

  return reduced;
}
