"""Whole-repo structural proof of AD-01/AD-02's "one door" property:

  POST /payments/create (or services/agent/tools.py's request_payment,
  which calls the exact same function)
       -> services/payments/service.py's create_payment()
       -> AgentGuard.evaluate()
       -> ALLOW
       -> services/payments/razorpay_client.create_order()

There must be no OTHER call site anywhere in the repository that invokes
razorpay_client.create_order, constructs a razorpay.Client, or otherwise
reaches the Razorpay Orders API. This is the whole-repo version of
tests/agent/test_tools.py's narrower, agent-scoped checks -- run here
against every .py file under apps/ and services/, not just the
AI-adjacent directories, so a future route or service added anywhere else
can't quietly open a second door.
"""

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

# Matches the raw SDK ("import razorpay" / "razorpay.Client(") but not
# "razorpay_client" (this codebase's own wrapper module name, which
# legitimately appears in several files' imports) -- \b won't split
# "razorpay" from a following "_", so "import razorpay_client" does not match.
RAW_SDK_PATTERN = re.compile(r"\bimport razorpay\b|\brazorpay\.Client\(")

# The only files allowed to construct a Razorpay client or import the raw
# SDK at all.
ALLOWED_RAZORPAY_CLIENT_FILES = {
    REPO_ROOT / "services" / "payments" / "razorpay_client.py",
    REPO_ROOT / "scripts" / "spike_razorpay.py",  # Day 1 standalone diagnostic, not app code
}

# The only files allowed to call razorpay_client.create_order (i.e. import
# or reference it) -- everything downstream of "the one door". Importing
# the razorpay_client WRAPPER module (not the raw SDK) is fine here --
# apps/api/routes/payments.py does it only to supply the default
# dependency-injected callable, never to call create_order itself.
ALLOWED_CREATE_ORDER_CALLERS = {
    REPO_ROOT / "services" / "payments" / "service.py",
    REPO_ROOT / "apps" / "api" / "routes" / "payments.py",  # get_create_order's default, tests override it
    REPO_ROOT / "services" / "payments" / "razorpay_client.py",  # the definition itself
    # AgentGuard Security Lab (upgrade task section 1): a merchant-only
    # tool that runs REAL scenarios through the REAL create_payment(),
    # supplying create_payment()'s own pre-existing, already-documented
    # injectable `create_order` parameter with a fake ("this module's own
    # tests, and nothing else" -- the Security Lab is the first non-test,
    # in-application caller of that same sanctioned override point, so a
    # presenter re-running a demo scenario doesn't hit the real Razorpay
    # network). It never imports razorpay_client or the raw SDK -- proven
    # independently by tests/security_lab/test_service.py's own
    # test_module_never_imports_razorpay_client_directly.
    REPO_ROOT / "services" / "security_lab" / "service.py",
    # Machine-facing commerce API (upgrade task): apps/api/routes/commerce.py
    # has its own get_create_order() dependency-injection default, an exact
    # copy of apps/api/routes/payments.py's own override point (so tests can
    # replace it the same way) -- it imports razorpay_client.create_order
    # only to hand it to services.payments.service.create_payment() as that
    # function's existing injectable parameter, never calling it itself. See
    # test_apps_api_routes_commerce_calls_create_payment_not_razorpay_directly
    # below for the same direct proof payments.py already has.
    REPO_ROOT / "apps" / "api" / "routes" / "commerce.py",
}


def _all_app_python_files():
    for base in (REPO_ROOT / "apps", REPO_ROOT / "services"):
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            yield path


def test_only_razorpay_client_py_constructs_a_razorpay_client_or_imports_the_sdk():
    for path in _all_app_python_files():
        content = path.read_text(encoding="utf-8")
        if RAW_SDK_PATTERN.search(content):
            assert path in ALLOWED_RAZORPAY_CLIENT_FILES, (
                f"{path} imports the Razorpay SDK or constructs a client -- "
                "only services/payments/razorpay_client.py may do this"
            )


def test_only_payments_service_and_route_reference_create_order():
    for path in _all_app_python_files():
        content = path.read_text(encoding="utf-8")
        if "create_order" in content:
            assert path in ALLOWED_CREATE_ORDER_CALLERS, (
                f"{path} references create_order -- only services/payments/service.py "
                "(the one door, AD-02) and its HTTP adapter may do this"
            )


def test_services_agent_tools_reaches_razorpay_only_through_create_payment():
    """The AI's only path to Razorpay: services/agent/tools.py ->
    services/payments/service.py::create_payment() -> (on ALLOW) ->
    razorpay_client.create_order(). Confirmed by the two checks above that
    tools.py itself never imports razorpay or references create_order
    directly; this test additionally confirms create_payment is the
    specific attribute tools.py imports (not some other, wider surface)."""
    tools_path = REPO_ROOT / "services" / "agent" / "tools.py"
    content = tools_path.read_text(encoding="utf-8")
    assert "from services.payments import service as payments_service" in content
    assert "payments_service.create_payment(" in content


def test_apps_api_routes_payments_calls_create_payment_not_razorpay_directly():
    """The route may import services.payments.razorpay_client (to supply
    get_create_order's default, dependency-injected callable) but must
    never call create_order() itself or import the raw SDK -- the actual
    call happens inside services/payments/service.py's create_payment(),
    on the ALLOW branch only."""
    payments_route_path = REPO_ROOT / "apps" / "api" / "routes" / "payments.py"
    content = payments_route_path.read_text(encoding="utf-8")
    assert "payments_service.create_payment" in content
    assert "razorpay_client.create_order(" not in content
    assert not RAW_SDK_PATTERN.search(content)


def test_apps_api_routes_commerce_calls_create_payment_not_razorpay_directly():
    """Same proof as the payments.py check above, for the machine-facing
    route -- a second HTTP caller of the same one door, not a second door."""
    commerce_route_path = REPO_ROOT / "apps" / "api" / "routes" / "commerce.py"
    content = commerce_route_path.read_text(encoding="utf-8")
    assert "payments_service.create_payment" in content
    assert "razorpay_client.create_order(" not in content
    assert not RAW_SDK_PATTERN.search(content)


def test_apps_mcp_never_imports_razorpay_or_calls_create_order_directly():
    """External AI / MCP Integration upgrade: apps/mcp/client.py and
    apps/mcp/server.py must reach Razorpay only by being an HTTP client of
    apps/api/routes/commerce.py's own POST /commerce/cart/{id}/pay --
    itself already proven above to call create_payment(), not Razorpay,
    directly. Explicit here (not just relying on _all_app_python_files()'s
    generic directory walk silently covering apps/mcp/*.py) so this
    specific "MCP cannot directly call Razorpay" property has its own
    permanent, readable proof, per the MCP task's own section 16
    instruction that this become part of the project's existing
    single-Razorpay-path protection."""
    for filename in ("client.py", "server.py"):
        content = (REPO_ROOT / "apps" / "mcp" / filename).read_text(encoding="utf-8")
        # "create_order" absent at all means neither the real function nor
        # a look-alike is ever called -- same precise-call-syntax check
        # test_apps_api_routes_payments_calls_create_payment_not_razorpay_directly
        # above uses ("razorpay_client.create_order(" not in content), just
        # simplified to "absent entirely" since these two files have no
        # legitimate reason to mention create_order at all, unlike
        # payments.py/commerce.py's own get_create_order() override point.
        assert "create_order" not in content
        assert "razorpay_client.create_order(" not in content
        assert not RAW_SDK_PATTERN.search(content)
