"""Run every AgentGuard benchmark back-to-back and write a combined
manifest to benchmarks/results/run_all_<stamp>.json.

Does NOT run the pytest regression suite (Benchmark 5) -- that is a
separate command so its own output/timing is captured cleanly:

    PYTHONPATH=. ./.venv/Scripts/python -m pytest tests/ -q \
        | tee benchmarks/results/pytest_<stamp>.txt

Usage:
    python -m benchmarks.run_all                 # full sizes (slow, ~15-25 min)
    python -m benchmarks.run_all --quick         # small sizes (~2 min) for a sanity pass
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent / "results"
PY = sys.executable

QUICK = "--quick" in sys.argv

# (module, [args])   -- args are the per-script sizing knobs
JOBS = [
    ("benchmarks.bench_security_scenarios", ["10"] if QUICK else ["50"]),
    ("benchmarks.bench_agentguard_latency", ["100"] if QUICK else ["500"]),
    ("benchmarks.bench_concurrency", ["3"] if QUICK else ["12"]),
    ("benchmarks.bench_e2e_latency", ["30"] if QUICK else ["300"]),
]


def main() -> None:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest = {
        "run_all_started_at": datetime.now(timezone.utc).isoformat(),
        "quick_mode": QUICK,
        "python": PY,
        "jobs": [],
    }
    overall_start = time.perf_counter()

    for module, args in JOBS:
        print(f"\n{'='*70}\n RUN: python -m {module} {' '.join(args)}\n{'='*70}")
        job_start = time.perf_counter()
        proc = subprocess.run(
            [PY, "-m", module, *args],
            cwd=str(Path(__file__).resolve().parents[1]),
            env={**_env()},
            capture_output=True,
            text=True,
        )
        elapsed = time.perf_counter() - job_start
        print(proc.stdout[-4000:])
        if proc.returncode != 0:
            print("STDERR:\n", proc.stderr[-4000:])
        manifest["jobs"].append({
            "module": module,
            "args": args,
            "returncode": proc.returncode,
            "elapsed_seconds": elapsed,
            "stdout_tail": proc.stdout[-2000:],
            "stderr_tail": proc.stderr[-2000:] if proc.returncode != 0 else "",
        })

    manifest["run_all_elapsed_seconds"] = time.perf_counter() - overall_start
    out = RESULTS_DIR / f"run_all_{stamp}.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nmanifest -> {out}")
    print("result files:")
    for f in sorted(RESULTS_DIR.glob("*.json")):
        print(f"  {f.name}")


def _env() -> dict:
    import os
    e = dict(os.environ)
    e["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    return e


if __name__ == "__main__":
    main()
