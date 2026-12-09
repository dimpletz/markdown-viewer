"""Regression tests for confirmed, reachable dependency advisories.

* GHSA-gm37-52c6-37mw (pymdown-extensions): exponential ReDoS in the caret, tilde and magiclink
  inline processors, all enabled by MarkdownProcessor and fed with untrusted Markdown.
* GHSA-g6x2-hccm-hh4m (Werkzeug): safe_join() accepted Windows device names with an empty
  NTFS stream marker (``NUL:``), so reading a static file URL could hang a server thread.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RENDERER = REPO_ROOT / "markdown_viewer" / "electron" / "renderer"

# Inputs from the published advisory; against a vulnerable release these run for minutes to hours.
REDOS_INPUTS = {
    "caret": "^a" + "^" * 44 + "b",
    "tilde": "~a" + "~" * 44 + "b",
    "magiclink": "http://a" + "." * 40 + " ",
}
RENDER_SNIPPET = (
    "import sys; from markdown_viewer.processors.markdown_processor import MarkdownProcessor;"
    "MarkdownProcessor().process(sys.argv[1])"
)


@pytest.mark.parametrize("kind", sorted(REDOS_INPUTS))
def test_untrusted_markdown_cannot_trigger_exponential_regex_backtracking(kind):
    timeout = 30
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), env.get("PYTHONPATH")]))
    try:
        completed = subprocess.run(
            [sys.executable, "-c", RENDER_SNIPPET, REDOS_INPUTS[kind]],
            env=env,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"rendering a short {kind} input did not finish within {timeout}s (ReDoS)")
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")[-500:]


def test_legitimate_inline_markup_still_renders():
    from markdown_viewer.processors.markdown_processor import MarkdownProcessor

    html = MarkdownProcessor().process("H~2~O and x^2^ and ~~gone~~ and https://example.com/a.b")
    assert "<sub>2</sub>" in html
    assert "<sup>2</sup>" in html
    assert '<a href="https://example.com/a.b"' in html


windows_only = pytest.mark.skipif(
    os.name != "nt", reason="Windows device names only exist on Windows"
)


@windows_only
@pytest.mark.parametrize("name", ["NUL:", "nul:", "CON:", "AUX:", "COM1:", "LPT1:", "NUL::$DATA"])
def test_safe_join_rejects_windows_device_names(name):
    from werkzeug.security import safe_join

    assert safe_join(str(RENDERER / "vendor"), name) is None


@windows_only
@pytest.mark.parametrize("route", ["styles", "scripts", "vendor"])
def test_static_routes_do_not_open_windows_device_names(route):
    from werkzeug.security import safe_join

    # Guard first: on a vulnerable Werkzeug the request below would hang instead of failing.
    if safe_join(str(RENDERER / route), "NUL:") is not None:
        pytest.fail("Werkzeug < 3.1.9: safe_join() accepts device names (GHSA-g6x2-hccm-hh4m)")

    from markdown_viewer.app import create_app

    client = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False}).test_client()
    for name in ("NUL:", "CON:", "NUL::$DATA"):
        assert client.get(f"/{route}/{name}").status_code == 404


def test_static_routes_still_serve_real_files_and_block_traversal():
    from markdown_viewer.app import create_app

    client = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False}).test_client()
    assert client.get("/vendor/purify.min.js").status_code == 200
    assert client.get("/scripts/app.js").status_code == 200
    for evil in ("../index.html", "..%2findex.html", "%2e%2e/index.html", "..\\index.html"):
        assert client.get(f"/vendor/{evil}").status_code == 404
