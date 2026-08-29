import Link from "next/link";

import { MachineCommerceRunner } from "@/components/dashboard/MachineCommerceRunner";

/**
 * Machine-facing commerce API upgrade, section 7 -- a merchant-facing demo
 * page showing an EXTERNAL AI buyer (not this store's own shopping agent)
 * transacting through apps/api/routes/commerce.py, gated by the same
 * AgentGuard boundary the human customer flow uses. Every run below hits
 * the real backend (api/dashboard/machine-commerce/run/route.ts) --
 * nothing here is a frontend animation over a scripted result.
 *
 * External AI / MCP Integration upgrade: added the "Connect an external
 * AI client" section below, honestly scoped -- MACHINE_API_TOKEN is never
 * rendered here (this is a Server Component; the value never reaches this
 * page's HTML or any client-side code, matching every other secret in
 * this project), and the copy does not claim Claude Desktop was actually
 * exercised from this page, because it wasn't -- see apps/mcp/README.md
 * for exactly what was and wasn't verified.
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

      <section className="flex flex-col gap-3 rounded-lg border border-dashed border-neutral-300 p-4 dark:border-neutral-700">
        <h2 className="font-semibold">Connect an external AI client</h2>
        <p className="text-sm text-neutral-500">
          The buttons above run a deterministic demo client against the real backend. This
          merchant also exposes a real{" "}
          <a
            href="https://modelcontextprotocol.io"
            className="underline"
            target="_blank"
            rel="noreferrer"
          >
            Model Context Protocol
          </a>{" "}
          interface (<code className="font-mono text-xs">apps/mcp/server.py</code>) so a
          genuinely external, MCP-capable AI client -- Claude Desktop or an equivalent -- can
          discover and transact with this merchant on its own, through the same AgentGuard
          boundary.
        </p>
        <p className="text-sm text-neutral-500">
          Setup instructions (including the Claude Desktop config) live in{" "}
          <code className="font-mono text-xs">apps/mcp/README.md</code> -- run from your own
          machine, using your own local <code className="font-mono text-xs">MACHINE_API_TOKEN</code>.
          Nothing on this page ever holds or transmits that token; it is a server-side-only
          credential.
        </p>
      </section>
    </main>
  );
}
