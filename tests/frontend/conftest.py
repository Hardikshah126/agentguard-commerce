"""Fixtures that run the real backend and real frontend as subprocesses.

These are genuine integration tests -- they exercise Next.js's actual
server-rendering against a live FastAPI process and the real seeded
database, not a mock of either. They are slower and heavier than the rest
of the suite (a few seconds of subprocess startup each), which is why they
live in their own directory rather than tests/api.

Requires Node/npm on PATH and apps/web/node_modules installed (`npm install`
in apps/web). If npm isn't available, these tests skip rather than fail --
they should never block the backend-only test run in an environment without
Node.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
API_PORT = 8010
WEB_PORT = 3010
API_BASE_URL = f"http://127.0.0.1:{API_PORT}"
WEB_BASE_URL = f"http://127.0.0.1:{WEB_PORT}"

NPM = shutil.which("npm")


def _wait_until_up(url: str, timeout_seconds: float = 30) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2)
            if response.status_code < 500:
                return
        except httpx.HTTPError as exc:
            last_error = exc
        time.sleep(0.5)
    raise RuntimeError(f"{url} did not become reachable in time: {last_error}")


@pytest.fixture(scope="module")
def running_api():
    process = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "apps.api.main:app",
            "--port", str(API_PORT),
        ],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_until_up(f"{API_BASE_URL}/health")
        yield API_BASE_URL
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture(scope="module")
def running_frontend(running_api):
    if NPM is None:
        pytest.skip("npm not found on PATH -- cannot run frontend integration tests")

    web_dir = REPO_ROOT / "apps" / "web"
    if not (web_dir / "node_modules").exists():
        pytest.skip("apps/web/node_modules not installed -- run `npm install` first")

    env = {**os.environ, "API_BASE_URL": running_api}
    process = subprocess.Popen(
        [NPM, "run", "dev", "--", "--port", str(WEB_PORT)],
        cwd=web_dir,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=(sys.platform == "win32"),
    )
    try:
        _wait_until_up(WEB_BASE_URL, timeout_seconds=60)
        yield WEB_BASE_URL
    finally:
        _terminate_process_tree(process)


def _terminate_process_tree(process: subprocess.Popen) -> None:
    """`npm run dev` (via shell=True on Windows) spawns a node child that
    outlives a plain process.terminate() on the shell/npm wrapper -- that
    child is the one actually holding the port. `taskkill /T` kills the
    whole tree rooted at the Popen PID, not just that one process."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        process.wait(timeout=10)
    else:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
