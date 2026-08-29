import Link from "next/link";

import { MachineCommerceRunner } from "@/components/dashboard/MachineCommerceRunner";

/**
 * Machine-facing commerce API upgrade, section 7 -- a merchant-facing demo
 * page showing an EXTERNAL AI buyer (not this store's own shopping agent)
 * transacting through apps/api/routes/commerce.py, gated by the same
 * AgentGuard boundary the human customer flow uses. Every run below hits
 * the real backend (api/dashboard/machine-commerce/run/route.ts) --
 * nothing here is a frontend animation over a scripted result.
 */
export default function MachineCommercePage() {
  return (
    <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-8">
      <header>
        <Link href="/dashboard" className="text-sm text-neutral-500 underline">
          ← Command Center
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">🤖 Machine Commerce</h1>
        <p className="text-sm text-neutral-500">
          The interface changed. The security boundary didn&apos;t.
        </p>
        <p className="mt-1 text-xs text-neutral-500">
          An external AI buyer -- not this store&apos;s own shopping agent -- discovers a
          product, builds a cart, confirms it, and requests payment through the real
          machine-facing commerce API (apps/api/routes/commerce.py), which is forced through
          the exact same AgentGuard evaluation and payment service every other path in this
          project uses.
        </p>
      </header>

      <section className="flex flex-col gap-3 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
        <p className="text-sm">
          <span className="font-medium">✓ The external AI can:</span> discover products,
          choose products, create/update a cart, request a transaction.
        </p>
        <p className="text-sm">
          <span className="font-medium">✕ The external AI cannot:</span> change authoritative
          prices, bypass customer confirmation, bypass AgentGuard, authorize its own payment,
          call Razorpay directly, or choose the final trusted payment amount.
        </p>
      </section>

      <MachineCommerceRunner />
    </main>
  );
}
