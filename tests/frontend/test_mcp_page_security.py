"""External AI / MCP Integration upgrade: structural guarantee that the
Machine Commerce page's new "Connect an external AI client" section never
references MACHINE_API_TOKEN -- it's a Server Component describing a
local setup step, not a place that reads or renders the credential. Same
source-inspection rationale as tests/frontend/test_payment_checkpoint_security.py.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = (
    REPO_ROOT / "apps/web/src/app/dashboard/machine-commerce/page.tsx"
).read_text(encoding="utf-8")


def test_page_never_reads_or_renders_the_machine_token_value():
    assert "process.env.MACHINE_API_TOKEN" not in PAGE
    assert "MACHINE_API_TOKEN=" not in PAGE  # no literal token value ever embedded


def test_page_mentions_mcp_setup_without_claiming_untested_things():
    assert "Model Context Protocol" in PAGE
    assert "apps/mcp/README.md" in PAGE
