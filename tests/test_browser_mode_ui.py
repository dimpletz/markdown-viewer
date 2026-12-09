"""Browser mode (same-origin UI served by Flask) under the application's no-eval CSP."""

# pylint: disable=redefined-outer-name

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = "# Caf\u00e9 \u65e5\u672c\n\nH~2~O ==marked==\n\n```mermaid\ngraph TD\n  A-->B\n```\n"


@pytest.fixture(scope="module")
def server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    code = f"from markdown_viewer.server import run_flask_app; run_flask_app(port={port})"
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUTF8="1", BACKEND_PORT=str(port))
    env.pop("MARKDOWN_VIEWER_DESKTOP_TOKEN", None)
    process = subprocess.Popen(  # pylint: disable=consider-using-with
        [sys.executable, "-c", code], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    else:
        process.kill()
        pytest.fail("the backend did not start")
    yield f"http://localhost:{port}"
    process.terminate()
    process.wait(timeout=10)


def test_browser_mode_renders_through_the_backend_with_csrf_and_without_eval(server):
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError as exc:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"Chromium is not installed: {str(exc).splitlines()[0]}")
        page = browser.new_page()
        console = []
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        statuses = []
        page.on(
            "response",
            lambda r: statuses.append(r.status) if r.url.endswith("/api/render") else None,
        )
        page.goto(server)
        deadline = time.time() + 60
        while not page.evaluate("() => !!(window.app && window.app.renderMarkdown)"):
            assert time.time() < deadline, "the UI did not initialise"
            time.sleep(0.25)
        page.evaluate(
            "async (md) => { window.app.currentMarkdown = md; await window.app.renderMarkdown(); }",
            DOCUMENT,
        )
        time.sleep(1.5)
        result = page.evaluate("""() => ({
              h1: document.querySelector('#preview h1')?.textContent,
              sub: !!document.querySelector('#preview sub'),
              mark: !!document.querySelector('#preview mark'),
              svg: !!document.querySelector('#preview svg'),
              banner: !document.getElementById('render-warning').hidden,
            })""")
        browser.close()

    assert statuses == [200]  # same-origin cookie + CSRF header worked; no desktop token involved
    assert result == {
        "h1": "Caf\u00e9 \u65e5\u672c",
        "sub": True,
        "mark": True,
        "svg": True,
        "banner": False,
    }
    assert not [line for line in console if "Content Security Policy" in line], console
