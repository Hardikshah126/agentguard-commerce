/**
 * Upgrade task section 2/6 -- a reusable transaction timeline. Renders
 * whatever events its caller passes; never invents a timestamp itself.
 * Each event's `timestamp` is either a real, stored ISO string or null
 * -- null renders as "Timestamp unavailable", never a fabricated time.
 * Used by the Security Lab (section 3) and reusable later by Order
 * Investigation (section 10) -- callers build the event list from
 * whatever real data they actually have (see services/security_lab/
 * service.py's ScenarioResult for the Security Lab's own real-timestamp
 * fields).
 */

export interface TimelineEvent {
  label: string;
  status: "done" | "failed" | "pending" | "skipped";
  timestamp: string | null;
  detail?: string;
}

const STATUS_ICON: Record<TimelineEvent["status"], string> = {
  done: "✓",
  failed: "✕",
  pending: "○",
  skipped: "—",
};

const STATUS_COLOR: Record<TimelineEvent["status"], string> = {
  done: "border-green-600 bg-green-600 text-white",
  failed: "border-red-600 bg-red-600 text-white",
  pending: "border-neutral-400 text-neutral-400",
  skipped: "border-neutral-700 text-neutral-600",
};

function formatTimestamp(timestamp: string | null): string {
  if (!timestamp) return "Timestamp unavailable";
  try {
    return new Date(timestamp).toLocaleString();
  } catch {
    return "Timestamp unavailable";
  }
}

export function TransactionTimeline({ events }: { events: TimelineEvent[] }) {
  if (events.length === 0) {
    return (
      <p className="rounded border border-dashed border-neutral-300 p-4 text-center text-sm text-neutral-500 dark:border-neutral-700">
        No timeline events recorded yet.
      </p>
    );
  }

  return (
    <ol className="flex flex-col">
      {events.map((event, i) => (
        <li key={i} className="flex gap-3">
          <div className="flex flex-col items-center">
            <span
              className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${STATUS_COLOR[event.status]}`}
              aria-hidden
            >
              {STATUS_ICON[event.status]}
            </span>
            {i < events.length - 1 && <span className="w-px flex-1 bg-neutral-300 dark:bg-neutral-700" />}
          </div>
          <div className="flex flex-col gap-0.5 pb-4">
            <span
              className={
                event.status === "skipped"
                  ? "text-sm text-neutral-500"
                  : "text-sm font-medium text-neutral-900 dark:text-neutral-100"
              }
            >
              {event.label}
            </span>
            <span className="text-xs text-neutral-500">{formatTimestamp(event.timestamp)}</span>
            {event.detail && <span className="text-xs text-neutral-500">{event.detail}</span>}
          </div>
        </li>
      ))}
    </ol>
  );
}
