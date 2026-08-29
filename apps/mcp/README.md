# AgentGuard Commerce — External AI / MCP interface

A thin [Model Context Protocol](https://modelcontextprotocol.io) adapter over the
existing machine-facing commerce API (`apps/api/routes/commerce.py`). It lets an
MCP-capable AI client (Claude Desktop, or any other MCP client) discover this
merchant's catalog, build a cart, confirm it, and request payment — all gated by the
exact same `AgentGuard`/`create_payment()` boundary every other path in this project
uses. See `docs/architecture.md`'s "External AI / MCP Commerce" section for the full
architecture and `apps/mcp/server.py`'s module docstring for the call chain.

## What is actually tested

- **Server-side, protocol-level, real backend:** `scripts/mcp_manual_demo.py` is a
  real MCP *client* — it spawns `python -m apps.mcp.server` as a subprocess and
  speaks the real MCP stdio protocol to it (`initialize` → `list_tools` →
  `call_tool`), exactly the transport and subprocess command a real MCP client uses.
  It ran the full happy-path (`search_products` → `create_shopping_session` →
  `create_cart` → `add_to_cart` → `confirm_cart` → `request_payment` → real `ALLOW`)
  and the adversarial path (same flow, then a 10x manipulated
  `requested_amount_paise` → real `BLOCK`, `cart_integrity: FAIL`,
  `razorpay_called: false`) against the real, running FastAPI backend. See the
  upgrade task's final report for the full transcript.
- **Automated tests** (`tests/mcp/`): the same two paths, plus a run through
  `apps.mcp.server.mcp.call_tool()` (the real async MCP dispatch path), against the
  real FastAPI app in-process via `httpx.ASGITransport` — no separate server process
  needed for `pytest`.

## What is NOT tested

**Claude Desktop was not installed on the machine this was built on, and could not be
installed or driven from this environment** (no native Windows GUI automation tool
available to the agent that built this). This means: an actual LLM inside a real MCP
client choosing which tools to call, in which order, from a natural-language request
like *"find me running shoes under ₹5,000 and help me buy the best one"* has **not**
been verified. `scripts/mcp_manual_demo.py` calls the tools in a fixed, scripted
order — it proves the server and the backend are real and protocol-correct, not that
an LLM will reliably choose the right tool sequence. If you have Claude Desktop (or
another MCP client) installed, the config below will let you verify that part
yourself in a few minutes.

## Running the server standalone

```bash
export MACHINE_API_TOKEN=<same value the backend was started with>
export API_BASE_URL=http://127.0.0.1:8000   # default; override if the backend runs elsewhere
python -m apps.mcp.server
```

It talks stdio — nothing will print except on error. It's meant to be launched by an
MCP client, not run interactively.

## Connecting Claude Desktop

1. Make sure the AgentGuard Commerce backend is running (`uvicorn apps.api.main:app`)
   and that `MACHINE_API_TOKEN` is set in its `.env` (see the repo root's
   `.env.example`).
2. Open Claude Desktop's config file:
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
3. Add an entry under `"mcpServers"` (create the file/key if it doesn't exist yet):

```json
{
  "mcpServers": {
    "agentguard-commerce": {
      "command": "C:\\Users\\hardi\\Documents\\Projects\\agentguard\\.venv\\Scripts\\python.exe",
      "args": ["-m", "apps.mcp.server"],
      "cwd": "C:\\Users\\hardi\\Documents\\Projects\\agentguard",
      "env": {
        "MACHINE_API_TOKEN": "<the same value the backend's .env has>",
        "API_BASE_URL": "http://127.0.0.1:8000"
      }
    }
  }
}
```

Use the **absolute path** to this project's `.venv` Python interpreter (not a bare
`python`) so Claude Desktop launches the exact environment `mcp`/`httpx` are
installed into, not whatever `python` resolves to on `PATH`. Restart Claude Desktop
after saving.

**Never commit `claude_desktop_config.json` or `MACHINE_API_TOKEN` to git.** The
token only ever needs to exist in this config file (read by the OS-level Claude
Desktop process) and in the backend's own `.env` — never in a browser, never in a
frontend bundle, never logged.

## Dependencies

- `mcp` — the official, Anthropic-maintained Model Context Protocol Python SDK. Only
  the stdio transport (`FastMCP.run()`'s default) is used; the SSE/Streamable-HTTP
  transports and their own web-server dependencies are never invoked.
- `sse-starlette<3` — pinned in `requirements.txt` purely to stop `pip`'s resolver
  from pulling in a newer `sse-starlette` that requires `starlette>=0.49`, which
  conflicts with FastAPI's own `starlette<0.47` pin. Confirmed clean via `pip check`
  after pinning; this project's own automated tests don't exercise `sse-starlette` at
  all (stdio-only usage).
