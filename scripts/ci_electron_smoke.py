#!/usr/bin/env python
"""Exercise the REAL Electron desktop app: main process, sandboxed preload, renderer and backend.

The app is launched with its real window options (``sandbox: true``) and driven over the Chrome
DevTools Protocol with Playwright. Three scenarios are run, each with a fresh backend:

* ``authenticated``  backend and Electron share a per-launch desktop token (``--desktop`` mode).
                     The document must be rendered by the BACKEND pipeline (Mermaid, sub/superscript,
                     marks, keyboard keys), PDF and Word export must work, and the hardening
                     checks (no env access, navigation restrictions, CSP without eval) must hold.
* ``missing-token``  Electron has no token: backend requests are refused and the user must be told
                     (visible banner and status) instead of silently getting a limited preview.
* ``wrong-token``    Electron has a token the backend does not accept: same expectation.

Usage (after ``npm ci`` in markdown_viewer/electron, ``pip install .`` and ``pip install playwright``):

    python scripts/ci_electron_smoke.py [--electron PATH] [--packaged]

``--packaged`` launches an electron-builder output (``Markdown Viewer.exe``) instead of ``electron .``.
Exit status 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ELECTRON_DIR = PROJECT_ROOT / "markdown_viewer" / "electron"
TOKEN_ENV = "MARKDOWN_VIEWER_DESKTOP_TOKEN"
CANARY_ENV = "MDV_SMOKE_CANARY"
CANARY_VALUE = "canary-" + secrets.token_hex(8)

DOCUMENT = (
    "# Caf\u00e9 \u65e5\u672c \u2705\n\n"
    "H~2~O, x^2^, ==marked== and ++ctrl+c++\n\n"
    "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
    "```python\nprint('hi')\n```\n\n"
    "Inline math $E=mc^2$.\n\n"
    "```mermaid\nsequenceDiagram\n  Alice->>Bob: H\u00e9llo \u65e5\u672c\n```\n\n"
    '<img src=x onerror="window.__pwned=1">\n'
)

RENDER = """() => {
  const p = document.querySelector('#preview');
  const banner = document.getElementById('render-warning');
  return {
    h1: p.querySelector('h1')?.textContent || null,
    table: !!p.querySelector('table td'),
    sub: !!p.querySelector('sub'),
    sup: !!p.querySelector('sup'),
    mark: !!p.querySelector('mark'),
    kbd: !!p.querySelector('kbd'),
    hljs: p.querySelectorAll('pre span').length,
    svgText: p.querySelector('svg')?.textContent || '',
    katex: p.querySelectorAll('.katex').length,
    scripts: p.querySelectorAll('script').length,
    handlers: Array.from(p.querySelectorAll('*'))
      .filter((e) => Array.from(e.attributes).some((a) => a.name.startsWith('on'))).length,
    pwned: window.__pwned || 0,
    bannerVisible: !!banner && !banner.hidden && banner.textContent.length > 0,
    bannerText: banner ? banner.textContent : '',
    status: document.getElementById('status-text').textContent,
  };
}"""

HARDENING = """async (canary) => {
  const api = window.electronAPI;
  const attempt = (fn) => { try { return fn(); } catch (e) { return 'ERR:' + e.name; } };
  const settle = (p) => p.then((v) => v, (e) => 'rejected:' + String(e.message || e).slice(0, 50));
  const strings = JSON.stringify(Object.entries(api).map(([k, v]) => [k, typeof v === 'function' ? '' : v]));
  return {
    globals: { require: typeof require, process: typeof process, module: typeof module },
    apiKeys: Object.keys(api).sort(),
    getEnv: typeof api.getEnv,
    backendPort: api.backendPort,
    apiMentionsCanary: strings.includes(canary),
    path: {
      dirname: attempt(() => window.path.dirname('C:\\\\a\\\\b.md')),
      join: attempt(() => window.path.join('a', 'b')),
    },
    badChannel: attempt(() => { api.invoke('evil-channel'); return 'NO-THROW'; }),
    clipboard: await settle(api.clipboard.writeText('smoke')),
    openJs: await settle(api.shell.openExternal('javascript:alert(1)')),
    openFile: await settle(api.shell.openExternal('file:///C:/Windows/win.ini')),
    eval: attempt(() => { eval('1'); return 'ALLOWED'; }),
    newFunction: attempt(() => { new Function('return 1'); return 'ALLOWED'; }),
  };
}"""

NAVIGATION = """async () => {
  const before = location.href;
  const opened = [];
  for (const url of ['data:text/html,<h1>x</h1>', 'javascript:window.__nav=1', 'ftp://example.com/x']) {
    const handle = window.open(url);
    opened.push(handle === null ? 'null' : 'WINDOW');
  }
  for (const url of ['data:text/html,<h1>x</h1>', 'file:///C:/Windows/win.ini', 'ftp://example.com/x']) {
    location.href = url;
    await new Promise((resolve) => setTimeout(resolve, 600));
  }
  return { opened, unchanged: location.href === before, nav: window.__nav || 0 };
}"""

IPC = """async ([doc, inside, outside, traversal]) => {
  const inv = (...a) => window.electronAPI.invoke(...a).then((v) => v, (e) => ({thrown: String(e.message)}));
  return {
    read: await inv('read-file', doc),
    readOutside: await inv('read-file', outside),
    readTraversal: await inv('read-file', traversal),
    readBadType: await inv('read-file', {path: doc}),
    writeInside: await inv('save-export-file', inside, [37, 80, 68, 70]),
    writeOutside: await inv('save-export-file', outside + '.mdv_should_fail', [1]),
  };
}"""

EXPORTS = """async () => {
  const html = document.querySelector('#preview').innerHTML;
  const out = {};
  for (const name of ['exportPDF', 'exportWord']) {
    try {
      const blob = name === 'exportPDF'
        ? await window.MarkdownViewerAPI.exportPDF(html, 'Caf\\u00e9 \\u65e5\\u672c')
        : await window.MarkdownViewerAPI.exportWord(html, '# Caf\\u00e9 \\u65e5\\u672c', 'Caf\\u00e9 \\u65e5\\u672c');
      const bytes = new Uint8Array(await new Response(blob).arrayBuffer());
      out[name] = { len: bytes.length, head: String.fromCharCode(...bytes.slice(0, 4)) };
    } catch (e) { out[name] = { error: String(e.message).slice(0, 120) }; }
  }
  return out;
}"""


def free_port() -> int:
    """Return an unused local TCP port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_http(url: str, tries: int = 160) -> bool:
    """Poll *url* until it answers."""
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=1).close()  # nosec B310 - fixed local http URL
            return True
        except OSError:
            time.sleep(0.5)
    return False


def default_electron() -> Path:
    """Locate (downloading it first if needed) the Electron binary installed by ``npm ci``."""
    package = ELECTRON_DIR / "node_modules" / "electron"
    if not (package / "path.txt").exists():
        subprocess.run(["node", str(package / "install.js")], check=True)  # official, checksummed
    return package / "dist" / (package / "path.txt").read_text(encoding="utf-8").strip()


class Checks:
    """Collects pass/fail expectations."""

    def __init__(self) -> None:
        self.failures: List[str] = []

    def expect(self, condition: bool, description: str) -> None:
        """Record one expectation."""
        print(f"  {'ok  ' if condition else 'FAIL'} {description}")
        if not condition:
            self.failures.append(description)


class Scenario:
    """One fresh backend plus one Electron instance."""

    def __init__(self, name: str, backend_token: Optional[str], app_token: Optional[str]) -> None:
        self.name = name
        self.backend_token = backend_token
        self.app_token = app_token
        self.work = Path(tempfile.mkdtemp(prefix="mdv_smoke_"))
        self.outside = self.work.parent / f"{self.work.name}_outside.txt"
        self.doc = self.work / "d\u00f6c_\u65e5\u672c.md"
        self.doc.write_text(DOCUMENT, encoding="utf-8")
        self.backend_port, self.cdp_port = free_port(), free_port()
        self.backend: Optional[subprocess.Popen] = None
        self.app: Optional[subprocess.Popen] = None

    def environment(self, token: Optional[str]) -> Dict[str, str]:
        """Process environment with the given desktop token (or none)."""
        env = {k: v for k, v in os.environ.items() if k != TOKEN_ENV}
        env.update(
            BACKEND_PORT=str(self.backend_port),
            PYTHONUTF8="1",
            ALLOWED_DOCUMENTS_DIR=str(self.work),
            **{CANARY_ENV: CANARY_VALUE},
        )
        if token:
            env[TOKEN_ENV] = token
        return env

    def start(self, command: List[str], cwd: Path) -> bool:
        """Start the backend and Electron; return True when both answer."""
        code = (
            "from markdown_viewer.server import run_flask_app; "
            f"run_flask_app(port={self.backend_port})"
        )
        self.backend = subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, "-c", code],
            env=self.environment(self.backend_token),
            cwd=str(self.work),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not wait_http(f"http://127.0.0.1:{self.backend_port}/api/health"):
            print("  backend did not answer /api/health")
            return False
        self.app = subprocess.Popen(  # pylint: disable=consider-using-with
            command + [f"--remote-debugging-port={self.cdp_port}"],
            cwd=str(cwd),
            env=self.environment(self.app_token),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not wait_http(f"http://127.0.0.1:{self.cdp_port}/json/version"):
            print(f"  Electron did not open its DevTools port (exit code {self.app.poll()})")
            return False
        return True

    def stop(self) -> None:
        """Terminate both processes and remove temporary files."""
        for process in (self.app, self.backend):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
        shutil.rmtree(self.work, ignore_errors=True)
        self.outside.unlink(missing_ok=True)


def observe_render(page, scenario: Scenario) -> dict:
    """Open the document through the app's real open flow and report what was rendered."""
    # Playwright's wait_for_function evaluates a string, which the app's CSP (no eval) forbids.
    ready = (
        "() => !!(window.electronAPI && window.app && typeof window.app.loadFile === 'function')"
    )
    deadline = time.time() + 60
    while not page.evaluate(ready):
        if time.time() > deadline:
            raise TimeoutError("the renderer did not finish initialising")
        time.sleep(0.25)
    # Let the start-up backend health check settle so it cannot overwrite the render status. This
    # wait is best-effort: the render checks below do not depend on the exact status text seen here.
    settle_deadline = time.time() + 20
    while time.time() < settle_deadline:
        status = page.evaluate("() => document.getElementById('status-text').textContent")
        if "Backend" in status or "Limited preview" in status:
            break
        time.sleep(0.25)
    time.sleep(1)
    page.evaluate("(p) => window.app.loadFile(p)", str(scenario.doc))
    page.wait_for_selector("#preview h1", timeout=30000)
    time.sleep(1.5)  # diagrams and math render asynchronously after the HTML is inserted
    return page.evaluate(RENDER)


def check_backend_pipeline(checks: Checks, render: dict, statuses: List[int]) -> None:
    """The full-feature (server-side) pipeline produced this preview."""
    checks.expect(
        statuses == [200], f"POST /api/render succeeded from the desktop window {statuses}"
    )
    checks.expect(
        render["h1"] is not None and "Caf" in render["h1"] and "\u65e5\u672c" in render["h1"],
        f"Unicode heading rendered {render['h1']!r}",
    )
    checks.expect(
        render["sub"] and render["sup"] and render["mark"] and render["kbd"],
        "server-side extensions rendered (subscript, superscript, mark, keys)",
    )
    checks.expect(
        "llo" in render["svgText"] and "\u65e5\u672c" in render["svgText"],
        "Mermaid diagram with Unicode text rendered as SVG",
    )
    checks.expect(
        render["table"] and render["hljs"] > 0 and render["katex"] > 0,
        "table, syntax highlighting and KaTeX rendered",
    )
    checks.expect(
        render["scripts"] == 0 and render["handlers"] == 0 and render["pwned"] == 0,
        "hostile HTML in the document is neutralised",
    )
    checks.expect(not render["bannerVisible"], "no degraded-rendering banner is shown")


def check_visible_failure(checks: Checks, render: dict, statuses: List[int]) -> None:
    """A refused backend must be reported to the user, not presented as full rendering."""
    checks.expect(
        statuses and all(s in (400, 403) for s in statuses),
        f"backend refused the unauthenticated request {statuses}",
    )
    checks.expect(
        render["bannerVisible"] and "Limited preview" in render["bannerText"],
        f"visible warning banner shown: {render['bannerText'][:70]!r}",
    )
    checks.expect(
        render["status"].startswith("Limited preview"),
        f"status bar reports the failure: {render['status']!r}",
    )
    checks.expect(
        not render["sub"] and not render["mark"],
        "the limited preview does not pretend to have server-side features",
    )


def check_hardening(checks: Checks, page, scenario: Scenario, browser) -> None:
    """Environment access, IPC, navigation, CSP and export checks in the real app."""
    h = page.evaluate(HARDENING, CANARY_VALUE)
    checks.expect(
        all(v == "undefined" for v in h["globals"].values()),
        f"renderer has no Node globals {h['globals']}",
    )
    checks.expect(
        h["getEnv"] == "undefined" and not h["apiMentionsCanary"],
        "arbitrary environment variables are not readable",
    )
    checks.expect(
        h["backendPort"] == scenario.backend_port,
        f"only the backend port is exposed {h['apiKeys']}",
    )
    checks.expect(
        h["path"] == {"dirname": "C:\\a", "join": "a" + os.sep + "b"},
        "sandbox-safe window.path helpers work",
    )
    checks.expect(str(h["badChannel"]).startswith("ERR:"), "unknown IPC channels are rejected")
    checks.expect(
        isinstance(h["clipboard"], dict) and h["clipboard"].get("success") is True,
        "clipboard write goes through the main process",
    )
    checks.expect(
        all(str(h[k]).startswith("rejected:") for k in ("openJs", "openFile")),
        "javascript: and file: URLs are not opened externally",
    )
    checks.expect(
        h["eval"] == "ERR:EvalError" and h["newFunction"] == "ERR:EvalError",
        f"CSP forbids eval and new Function ({h['eval']}, {h['newFunction']})",
    )

    navigation = page.evaluate(NAVIGATION)
    checks.expect(
        navigation["opened"] == ["null"] * 3 and len(browser.contexts[0].pages) == 1,
        f"window.open is denied {navigation['opened']}",
    )
    checks.expect(
        navigation["unchanged"] and navigation["nav"] == 0,
        "the app window cannot be navigated away from the bundled UI",
    )

    scenario.outside.write_text("secret", encoding="utf-8")
    traversal = f"{scenario.work}/../{scenario.outside.name}"
    inside = scenario.work / "export.bin"
    ipc = page.evaluate(IPC, [str(scenario.doc), str(inside), str(scenario.outside), traversal])
    checks.expect(
        ipc["read"].get("success") is True, "file inside ALLOWED_DOCUMENTS_DIR is readable"
    )
    checks.expect(
        all(
            ipc[k].get("success") is not True
            for k in ("readOutside", "readTraversal", "readBadType")
        ),
        "reads outside the allowed directory, traversal and non-string paths are denied",
    )
    checks.expect(
        ipc["writeInside"].get("success") is True and inside.exists(),
        "export write inside ALLOWED_DOCUMENTS_DIR works",
    )
    checks.expect(
        ipc["writeOutside"].get("success") is not True
        and not Path(str(scenario.outside) + ".mdv_should_fail").exists(),
        "export write outside ALLOWED_DOCUMENTS_DIR is denied",
    )

    exports = page.evaluate(EXPORTS)
    checks.expect(
        exports["exportPDF"].get("head") == "%PDF" and exports["exportPDF"]["len"] > 1000,
        f"PDF export works through the desktop window {exports['exportPDF']}",
    )
    checks.expect(
        exports["exportWord"].get("head", "").startswith("PK")
        and exports["exportWord"]["len"] > 1000,
        f"Word export works through the desktop window {exports['exportWord']}",
    )


def run_scenario(playwright, checks: Checks, scenario: Scenario, command, cwd, full: bool) -> None:
    """Run one scenario end to end and verify a clean shutdown."""
    print(f"[{scenario.name}]")
    try:
        started = scenario.start(command, cwd)
        checks.expect(started, "backend and Electron start")
        if not started:
            return
        browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{scenario.cdp_port}")
        page = browser.contexts[0].pages[0]
        statuses: List[int] = []
        cors: List[str] = []
        console: List[str] = []

        def record_render(response) -> None:
            if response.url.endswith("/api/render") and response.request.method == "POST":
                statuses.append(response.status)
                cors.append(str(response.headers.get("access-control-allow-origin")))

        page.on("response", record_render)
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        render = observe_render(page, scenario)
        print(f"  info Access-Control-Allow-Origin on /api/render responses: {cors}")
        startup_console = list(console)  # before the hardening probes deliberately trip the CSP
        if full:
            check_backend_pipeline(checks, render, statuses)
            # The hostile <img onerror> in the document is expected to be blocked by the CSP too.
            unexpected = [
                line
                for line in startup_console
                if "Content Security Policy" in line and "inline event handler" not in line
            ]
            checks.expect(
                not unexpected, f"no unexpected Content-Security-Policy violations {unexpected[:2]}"
            )
            check_hardening(checks, page, scenario, browser)
        else:
            check_visible_failure(checks, render, statuses)
        try:
            browser.contexts[0].new_cdp_session(page).send("Browser.close")
        except Exception:  # pylint: disable=broad-exception-caught  # connection drops on quit
            pass
        try:
            code = scenario.app.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = "timeout"
        checks.expect(code == 0, f"Electron exits cleanly ({code})")
    finally:
        scenario.stop()


def main() -> int:
    """Run all scenarios."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--electron", type=Path, default=None, help="Electron executable")
    parser.add_argument("--packaged", action="store_true", help="--electron is a packaged app")
    args = parser.parse_args()
    for stream in (
        sys.stdout,
        sys.stderr,
    ):  # CP1252 consoles cannot encode the test document's text
        stream.reconfigure(errors="backslashreplace")
    from playwright.sync_api import sync_playwright  # pylint: disable=import-outside-toplevel

    exe = args.electron or default_electron()
    command = [str(exe)] if args.packaged else [str(exe), "."]
    cwd = exe.parent if args.packaged else ELECTRON_DIR
    token = secrets.token_urlsafe(32)
    checks = Checks()
    with sync_playwright() as playwright:
        run_scenario(
            playwright, checks, Scenario("authenticated", token, token), command, cwd, True
        )
        run_scenario(
            playwright, checks, Scenario("missing-token", token, None), command, cwd, False
        )
        run_scenario(
            playwright,
            checks,
            Scenario("wrong-token", token, secrets.token_urlsafe(32)),
            command,
            cwd,
            False,
        )
    print(json.dumps({"failed": checks.failures}, ensure_ascii=False))
    return 1 if checks.failures else 0


if __name__ == "__main__":
    sys.exit(main())
