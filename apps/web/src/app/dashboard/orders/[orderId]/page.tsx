import Link from "next/link";
import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { CHECK_LABELS, CHECK_ORDER } from "@/lib/agentGuardChecks";
import { getOrderDetail } from "@/lib/dashboardApi";
import { formatPaiseAsRupees } from "@/lib/format";
import type { OrderDetail } from "@/lib/types";
import { SecurityPosture } from "@/components/dashboard/SecurityPosture";
import { TransactionTimeline, type TimelineEvent } from "@/components/dashboard/TransactionTimeline";

/**
 * Upgrade task section 6/10 -- Order Investigation. Every field rendered
 * here is a straight read of services/analytics/service.py's
 * get_order_detail -- no recomputation, no re-evaluation, and nothing
 * Razorpay-shaped beyond the order/payment ids Razorpay itself assigned
 * (never a key, secret, or webhook signature; see
 * apps/api/schemas/dashboard.py's OrderDetailOut comment).
 */
export default async function OrderInvestigationPage({
  params,
}: {
  params: Promise<{ orderId: string }>;
}) {
  const { orderId } = await params;
  const order = await getOrderDetail(orderId);
  if (!order) notFound();

  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header>
        <Link href="/dashboard" className="text-sm text-neutral-500 underline">
          ← Command Center
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">Order Investigation</h1>
        <p className="font-mono text-xs text-neutral-500">{order.order_id}</p>
      </header>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
          <h2 className="font-semibold">Order</h2>
          <Row label="Status" value={<StatusBadge status={order.status} />} />
          <Row label="Customer" value={order.customer_label} />
          <Row label="Amount" value={formatPaiseAsRupees(order.amount_paise)} />
          <Row label="Razorpay Order" value={<span className="font-mono text-xs">{order.razorpay_order_id ?? "—"}</span>} />
          <Row label="Razorpay Payment" value={<span className="font-mono text-xs">{order.razorpay_payment_id ?? "—"}</span>} />
          <Row label="Created" value={new Date(order.created_at).toLocaleString()} />
          <Row label="Updated" value={new Date(order.updated_at).toLocaleString()} />
        </section>

        <SecurityPosture checks={order.checks} decision={order.decision} />
      </div>

      <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
        <h2 className="font-semibold">Cart Contents</h2>
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-neutral-200 text-xs text-neutral-500 dark:border-neutral-800">
              <th className="py-2 pr-3 font-medium">Product</th>
              <th className="py-2 pr-3 font-medium">Qty</th>
              <th className="py-2 pr-3 font-medium">Unit Price</th>
              <th className="py-2 pr-3 font-medium">Line Total</th>
            </tr>
          </thead>
          <tbody>
            {order.items.map((item) => (
              <tr key={item.product_id} className="border-b border-neutral-100 dark:border-neutral-900">
                <td className="py-2 pr-3">{item.name}</td>
                <td className="py-2 pr-3">{item.quantity}</td>
                <td className="py-2 pr-3 font-mono">{formatPaiseAsRupees(item.unit_price_paise)}</td>
                <td className="py-2 pr-3 font-mono">{formatPaiseAsRupees(item.line_total_paise)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
        <h2 className="font-semibold">AgentGuard Evaluation</h2>
        <Row label="Decision" value={<StatusBadge status={order.decision} />} />
        <Row
          label="Requested Amount"
          value={order.requested_amount_paise !== null ? formatPaiseAsRupees(order.requested_amount_paise) : "—"}
        />
        <Row label="Authoritative Amount" value={formatPaiseAsRupees(order.authoritative_amount_paise)} />
        <Row label="Idempotency Key" value={<span className="font-mono text-xs">{order.idempotency_key}</span>} />
        <ul className="mt-2 flex flex-col gap-1 text-sm">
          {CHECK_ORDER.map((name) => (
            <li key={name} className="flex items-center justify-between gap-3">
              <span className="text-neutral-500">{CHECK_LABELS[name]}</span>
              <span
                className={
                  order.checks[name] === "PASS"
                    ? "font-mono text-green-700 dark:text-green-400"
                    : "font-mono text-red-700 dark:text-red-400"
                }
              >
                {order.checks[name] === "PASS" ? "✓ PASS" : "✗ FAIL"}
              </span>
            </li>
          ))}
        </ul>
      </section>

      <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
        <h2 className="font-semibold">Transaction Timeline</h2>
        <TransactionTimeline events={buildOrderTimelineEvents(order)} />
      </section>

      {order.audit_events.length > 0 && (
        <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
          <h2 className="font-semibold">Related Audit Events</h2>
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-neutral-200 text-xs text-neutral-500 dark:border-neutral-800">
                <th className="py-2 pr-3 font-medium">Actor</th>
                <th className="py-2 pr-3 font-medium">Action</th>
                <th className="py-2 pr-3 font-medium">Outcome</th>
                <th className="py-2 pr-3 font-medium">Time</th>
              </tr>
            </thead>
            <tbody>
              {order.audit_events.map((event) => (
                <tr key={event.id} className="border-b border-neutral-100 dark:border-neutral-900">
                  <td className="py-2 pr-3">{event.actor}</td>
                  <td className="py-2 pr-3 font-mono text-xs">{event.action}</td>
                  <td className="py-2 pr-3">
                    {event.decision ?? "—"}
                    {event.reason && <span className="ml-1 text-xs text-neutral-500">({event.reason})</span>}
                  </td>
                  <td className="py-2 pr-3 text-xs text-neutral-500">
                    {new Date(event.timestamp).toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </main>
  );
}

/**
 * Real timestamps only -- confirmed_at (customer_confirmations),
 * guard_decision_at (guard_decisions.created_at), created_at
 * (orders.created_at), and the real audit_logs.timestamp for a
 * PAYMENT_SUCCESS/PAYMENT_FAILED row if one exists. No timestamp here is
 * computed or defaulted to "now" -- an order with no terminal payment
 * event yet renders that step as "pending" with a null timestamp, which
 * TransactionTimeline renders as "Timestamp unavailable".
 */
function buildOrderTimelineEvents(order: OrderDetail): TimelineEvent[] {
  const terminalEvent = order.audit_events.find(
    (event) => event.action === "PAYMENT_SUCCESS" || event.action === "PAYMENT_FAILED",
  );

  const events: TimelineEvent[] = [
    {
      label: "Customer confirmed cart",
      status: order.confirmed_at ? "done" : "skipped",
      timestamp: order.confirmed_at,
    },
    {
      label: `AgentGuard evaluation → ${order.decision}`,
      status: order.decision === "ALLOW" ? "done" : "failed",
      timestamp: order.guard_decision_at,
    },
    {
      label: "Order created (Razorpay order created)",
      status: "done",
      timestamp: order.created_at,
    },
  ];

  if (terminalEvent) {
    events.push({
      label: `Payment ${terminalEvent.decision ?? terminalEvent.action}`,
      status: terminalEvent.action === "PAYMENT_SUCCESS" ? "done" : "failed",
      timestamp: terminalEvent.timestamp,
    });
  } else {
    events.push({
      label: "Payment outcome",
      status: "pending",
      timestamp: null,
      detail: "No PAYMENT_SUCCESS or PAYMENT_FAILED audit event recorded yet.",
    });
  }

  return events;
}

function StatusBadge({ status }: { status: string }) {
  const positive = status === "ALLOW" || status === "PAID";
  const negative = status === "BLOCK" || status === "FAILED";
  const color = positive
    ? "text-green-700 dark:text-green-400"
    : negative
      ? "text-red-700 dark:text-red-400"
      : "text-neutral-500";
  return <span className={color}>{status}</span>;
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 text-sm">
      <span className="text-neutral-500">{label}</span>
      <span>{value}</span>
    </div>
  );
}
