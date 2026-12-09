"""Runs the real-Electron smoke test (scripts/ci_electron_smoke.py) as part of the test suite.

It needs the Electron binary (``npm ci`` in markdown_viewer/electron, then
``node node_modules/electron/install.js``), Playwright's Chromium and a desktop session, so it is
skipped where those are not available (for example the headless Linux compatibility images). CI
runs the script directly in its desktop job.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ELECTRON_PACKAGE = ROOT / "markdown_viewer" / "electron" / "node_modules" / "electron"

pytestmark = pytest.mark.skipif(
    not (ELECTRON_PACKAGE / "path.txt").exists()
    or not (ELECTRON_PACKAGE / "dist").exists()
    or (sys.platform.startswith("linux") and not os.environ.get("DISPLAY")),
    reason="the Electron binary or a desktop session is not available",
)


def test_real_electron_app_renders_through_the_backend_and_enforces_hardening():
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "ci_electron_smoke.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=900,
        check=False,
        env=dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8="1"),
    )
    assert completed.returncode == 0, completed.stdout[-6000:] + completed.stderr[-2000:]
