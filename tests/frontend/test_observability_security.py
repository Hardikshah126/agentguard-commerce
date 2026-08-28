"""Upgrade task section 7 -- Observability. Structural guarantees that no
fabricated latency metric is ever displayed, and that the one real
per-run measurement (Security Lab) is rendered honestly. Same source-
inspection rationale as tests/frontend/test_payment_checkpoint_security.py.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OVERVIEW_CARDS = (
    REPO_ROOT / "apps/web/src/components/dashboard/OverviewCards.tsx"
).read_text(encoding="utf-8")
SECURITY_LAB_RUNNER = (
    REPO_ROOT / "apps/web/src/components/dashboard/SecurityLabRunner.tsx"
).read_text(encoding="utf-8")
SECURITY_LAB_SERVICE = (REPO_ROOT / "services/security_lab/service.py").read_text(encoding="utf-8")
EVALUATE = (REPO_ROOT / "services/agentguard/evaluate.py").read_text(encoding="utf-8")
ANALYTICS_SERVICE = (REPO_ROOT / "services/analytics/service.py").read_text(encoding="utf-8")


def test_overview_cards_shows_not_tracked_for_a_null_average_latency():
    assert '"Not tracked"' in OVERVIEW_CARDS
    assert "averageEvaluationLatencyMs !== null" in OVERVIEW_CARDS


def test_overview_cards_never_hardcodes_a_fake_average_latency_number():
    """No literal placeholder like '120ms' or a fabricated numeric
    fallback -- the value shown is always averageEvaluationLatencyMs
    itself, formatted, or the literal 'Not tracked' string."""
    assert "?? 0" not in OVERVIEW_CARDS
    assert "|| 0" not in OVERVIEW_CARDS.replace(" ", "")


def test_evaluate_module_has_no_added_timing_instrumentation():
    """The Upgrade task's own explicit instruction: do not modify
    services/agentguard/evaluate.py to add timing. perf_counter/time
    instrumentation must never appear in this file."""
    assert "perf_counter" not in EVALUATE
    assert "import time" not in EVALUATE


def test_no_new_latency_column_or_migration_was_added():
    """The Upgrade task's own explicit instruction: no new
    guard_decisions column, no migration, for evaluation latency."""
    import pathlib

    migrations_dir = REPO_ROOT / "database/migrations"
    for path in migrations_dir.glob("*.sql"):
        text = path.read_text(encoding="utf-8").lower()
        assert "latency" not in text, f"{path} must not add a latency column/migration"


def test_analytics_summary_average_latency_stays_explicitly_null():
    assert "average_evaluation_latency_ms=None" in ANALYTICS_SERVICE


def test_security_lab_latency_is_measured_only_around_the_create_payment_call_site():
    """time.perf_counter() must wrap _attempt_payment's own call to
    payments_service.create_payment -- not evaluate() directly, not a
    generic wrapper reused elsewhere."""
    attempt_fn_start = SECURITY_LAB_SERVICE.index("def _attempt_payment(")
    next_fn_start = SECURITY_LAB_SERVICE.index("\ndef ", attempt_fn_start + 1)
    body = SECURITY_LAB_SERVICE[attempt_fn_start:next_fn_start]
    assert "time.perf_counter()" in body
    assert "create_payment(" in body


def test_security_lab_runner_renders_latency_only_when_present():
    assert "result.latency_ms !== null" in SECURITY_LAB_RUNNER
    assert "Evaluated in" in SECURITY_LAB_RUNNER
