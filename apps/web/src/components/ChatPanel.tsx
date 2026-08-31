"use client";

import { useState } from "react";

import { CartPanel } from "@/components/CartPanel";
import { ConfirmationPanel } from "@/components/ConfirmationPanel";
import { PaymentPanel } from "@/components/PaymentPanel";
import { ProductCard } from "@/components/ProductCard";
import type { Cart, Confirmation, Product } from "@/lib/types";

/**
 * Conversational shopping panel. Client Component (needs message-list
 * state and fetch-on-submit) -- everything else on this page stays server-
 * rendered per Day 2. Talks to same-origin /api routes, not the FastAPI
 * backend directly, so the backend's address stays a server-only secret
 * (apps/web/src/app/api route.ts handlers proxy it) -- the same principle
 * as lib/api.ts's server-only API_BASE_URL.
 *
 * Day 4: session continuity is now a bearer token (`sessionToken`), not a
 * plain id in the request body -- matches apps/api/schemas/agent.py's
 * ChatRequest, which no longer accepts session_id at all (AD-09:
 * client-supplied session_id is never trusted for authorization). The
 * token is returned once, on whichever call first creates the session
 * (usually the very first message -- no separate "log in" step needed).
 */

interface ChatMessage {
  role: "customer" | "agent";
  text: string;
  products?: Product[];
}

interface ChatApiResponse {
  session_id: string;
  session_token: string | null;
  reply: string;
  products: Product[];
  cart: Cart | null;
}

export function ChatPanel() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionToken, setSessionToken] = useState<string | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [removingItemId, setRemovingItemId] = useState<string | null>(null);

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    setMessages((prev) => [...prev, { role: "customer", text: trimmed }]);
    setInput("");
    setLoading(true);
    setError(null);

    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (sessionToken) {
        headers["Authorization"] = `Bearer ${sessionToken}`;
      }

      const response = await fetch("/api/chat", {
        method: "POST",
        headers,
        body: JSON.stringify({ message: trimmed }),
      });

      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }

      const data: ChatApiResponse = await response.json();
      if (data.session_token) {
        setSessionToken(data.session_token);
      }
      setCart(data.cart);
      setMessages((prev) => [
        ...prev,
        { role: "agent", text: data.reply, products: data.products },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }

  async function removeItem(itemId: string) {
    if (!cart || !sessionToken) return;
    setRemovingItemId(itemId);
    setError(null);

    try {
      const response = await fetch(`/api/cart/${cart.id}/items/${itemId}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${sessionToken}` },
      });

      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail ?? `Request failed (${response.status})`);
      }

      const updated: Cart = await response.json();
      setCart(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove that item.");
    } finally {
      setRemovingItemId(null);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <section className="flex flex-col gap-4 rounded-lg border border-neutral-200 p-4 dark:border-neutral-800">
        <div>
          <h2 className="font-semibold">Ask UrbanKicks</h2>
          <p className="text-sm text-neutral-500">
            Try: &ldquo;I need running shoes under Rs 5,000 for daily
            training. I don&apos;t want black.&rdquo;
          </p>
        </div>

        {messages.length > 0 && (
          <div className="flex flex-col gap-4">
            {messages.map((message, index) => (
              <div key={index} className="flex flex-col gap-2">
                <div
                  className={
                    message.role === "customer"
                      ? "self-end rounded-lg bg-neutral-900 px-3 py-2 text-sm text-white dark:bg-white dark:text-neutral-900"
                      : "self-start whitespace-pre-wrap rounded-lg bg-neutral-100 px-3 py-2 text-sm dark:bg-neutral-800"
                  }
                >
                  {message.text}
                </div>
                {message.products && message.products.length > 0 && (
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {message.products.map((product) => (
                      <ProductCard key={product.id} product={product} />
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {loading && <p className="text-sm text-neutral-500">Thinking…</p>}
        {error && (
          <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-400">
            {error}
          </p>
        )}

        <form
          onSubmit={(event) => {
            event.preventDefault();
            void sendMessage(input);
          }}
          className="flex gap-2"
        >
          <input
            type="text"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder="I need running shoes under Rs 5,000..."
            disabled={loading}
            className="flex-1 rounded border border-neutral-300 bg-transparent px-3 py-2 text-sm dark:border-neutral-700"
          />
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="rounded bg-neutral-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-neutral-900"
          >
            Send
          </button>
        </form>
      </section>

      {cart && (
        <CartPanel cart={cart} onRemoveItem={removeItem} removingItemId={removingItemId} />
      )}

      {cart && cart.items.length > 0 && (
        <ConfirmationPanel
          cart={cart}
          sessionToken={sessionToken}
          confirmation={confirmation}
          onConfirmed={setConfirmation}
        />
      )}

      {cart && cart.items.length > 0 && (
        <PaymentPanel
          cart={cart}
          confirmation={confirmation}
          sessionToken={sessionToken}
          onReconfirmed={setConfirmation}
        />
      )}
    </div>
  );
}
