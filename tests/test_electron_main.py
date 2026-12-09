"""Loads ``main.js`` under Node with a stub ``electron`` module to test the main-process security.

Covers the desktop token handling, navigation/window-open restrictions, IPC sender validation and
the clipboard/external-link handlers. (The real application is covered by
``scripts/ci_electron_smoke.py``.)
"""

# pylint: disable=redefined-outer-name

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

MAIN = Path(__file__).resolve().parents[1] / "markdown_viewer" / "electron" / "main.js"
TOKEN = "t" * 43
RENDERER = (MAIN.parent / "renderer").resolve().as_uri() + "/"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")

HARNESS = r"""
const Module = require("module");
const fs = require("fs");
const state = { handlers: {}, appOn: {}, opened: [], clipboard: [], hook: null, warnings: [], windows: 0 };
class FakeWindow {
  constructor() { state.windows += 1; this.webContents = { send() {}, once() {}, openDevTools() {} }; }
  loadFile() {}
  on() {}
  isDestroyed() { return false; }
  static getAllWindows() { return []; }
}
const electron = {
  app: { on: (name, fn) => { state.appOn[name] = fn; }, whenReady: () => Promise.resolve(), quit() {} },
  BrowserWindow: FakeWindow,
  Menu: { buildFromTemplate: () => ({}), setApplicationMenu() {} },
  dialog: { showOpenDialog: async () => ({ canceled: true }), showSaveDialog: async () => ({}), showMessageBox() {} },
  ipcMain: { handle: (channel, fn) => { state.handlers[channel] = fn; } },
  clipboard: { writeText: (text) => state.clipboard.push(text) },
  session: { defaultSession: { webRequest: { onBeforeSendHeaders: (filter, cb) => { state.hook = { filter, cb }; } } } },
  shell: { openExternal: (url) => { state.opened.push(url); return Promise.resolve(); } },
};
const originalLoad = Module._load;
Module._load = function (request, ...rest) { return request === "electron" ? electron : originalLoad.call(this, request, ...rest); };
console.warn = (message) => state.warnings.push(String(message));

const [mainPath, renderer, docPath] = process.argv.slice(1);
const hadTokenBefore = Boolean(process.env.MARKDOWN_VIEWER_DESKTOP_TOKEN);
require(mainPath);

const trustedEvent = () => { const mainFrame = { url: renderer + "index.html" }; return { senderFrame: mainFrame, sender: { mainFrame } }; };
const frameEvent = (url, sameAsMain = true) => { const mainFrame = { url: renderer + "index.html" }; const frame = sameAsMain ? mainFrame : { url }; mainFrame.url = sameAsMain ? url : mainFrame.url; return { senderFrame: frame, sender: { mainFrame } }; };
const attempt = async (fn) => { try { return { ok: true, value: await fn() }; } catch (e) { return { ok: false, error: String(e.message) }; } };

setTimeout(async () => {
  const out = { hadTokenBefore, tokenStillInEnv: Boolean(process.env.MARKDOWN_VIEWER_DESKTOP_TOKEN), windows: state.windows };
  out.hookFilter = state.hook ? state.hook.filter : null;
  out.warnings = state.warnings;

  const withFrame = async (frame) => new Promise((resolve) => state.hook.cb({ requestHeaders: { Accept: "x" }, frame }, resolve));
  if (state.hook) {
    out.headerTrusted = (await withFrame({ url: renderer + "index.html?x=1" })).requestHeaders;
    out.headerForeign = (await withFrame({ url: "https://evil.example/" })).requestHeaders;
    out.headerFileOutside = (await withFrame({ url: "file:///C:/elsewhere/index.html" })).requestHeaders;
    out.headerNoFrame = (await withFrame(undefined)).requestHeaders;
  }

  const contents = { handlers: {}, listeners: {} };
  contents.setWindowOpenHandler = (fn) => { contents.windowOpen = fn; };
  contents.on = (name, fn) => { contents.listeners[name] = fn; };
  state.appOn["web-contents-created"]({}, contents);
  const navigate = (name, url) => { let prevented = false; contents.listeners[name]({ preventDefault() { prevented = true; } }, url); return prevented; };
  out.windowOpen = [];
  for (const url of ["https://example.com/a", "javascript:alert(1)", "file:///C:/Windows/win.ini", "data:text/html,x", "mailto:a@b.c", "not a url"]) {
    out.windowOpen.push(contents.windowOpen({ url }).action);
  }
  out.opened = state.opened.slice();
  state.opened.length = 0;
  out.navTrusted = navigate("will-navigate", renderer + "index.html");
  out.navForeign = ["https://example.com/", "file:///C:/Windows/win.ini", "javascript:1", "data:text/html,x", "ftp://x/"].map((u) => navigate("will-navigate", u));
  out.redirectForeign = navigate("will-redirect", "https://example.com/");
  out.openedAfterNav = state.opened.slice();
  let webviewPrevented = false;
  contents.listeners["will-attach-webview"]({ preventDefault() { webviewPrevented = true; } });
  out.webviewPrevented = webviewPrevented;

  out.channels = Object.keys(state.handlers).sort();
  out.untrusted = {};
  const bad = [["foreign main frame", frameEvent("https://evil.example/")], ["file outside app", frameEvent("file:///C:/x/index.html")], ["subframe", frameEvent(renderer + "index.html", false)], ["no frame", { senderFrame: null, sender: { mainFrame: {} } }]];
  for (const [label, event] of bad) {
    out.untrusted[label] = {};
    for (const channel of out.channels) {
      out.untrusted[label][channel] = (await attempt(() => state.handlers[channel](event, docPath, "x"))).ok;
    }
  }
  out.trustedRead = (await attempt(() => state.handlers["read-file"](trustedEvent(), docPath))).value;
  out.readBadType = (await attempt(() => state.handlers["read-file"](trustedEvent(), { path: docPath }))).value;
  out.readEmpty = (await attempt(() => state.handlers["read-file"](trustedEvent(), ""))).value;
  out.readOutside = (await attempt(() => state.handlers["read-file"](trustedEvent(), process.platform === "win32" ? "C:\\Windows\\win.ini" : "/etc/passwd"))).value;
  out.clipboard = [
    (await state.handlers["write-clipboard"](trustedEvent(), 42)).success,
    (await state.handlers["write-clipboard"](trustedEvent(), "x".repeat(50 * 1024 * 1024 + 1))).success,
    (await state.handlers["write-clipboard"](trustedEvent(), "ok")).success,
  ];
  out.clipboardWritten = state.clipboard;
  state.opened.length = 0;
  out.external = [];
  for (const url of ["javascript:alert(1)", "file:///C:/Windows/win.ini", 5, null, "https://example.com/x", "mailto:a@b.c"]) {
    out.external.push((await state.handlers["open-external"](trustedEvent(), url)).success);
  }
  out.externalOpened = state.opened.slice();
  console.log(JSON.stringify(out));
}, 50);
"""


def run_harness(env_extra: dict, document: Path) -> dict:
    """Run the harness with the given environment and return its JSON report."""
    import os  # pylint: disable=import-outside-toplevel

    env = {k: v for k, v in os.environ.items() if k != "MARKDOWN_VIEWER_DESKTOP_TOKEN"}
    env.update(env_extra, ALLOWED_DOCUMENTS_DIR=str(document.parent), BACKEND_PORT="5099")
    completed = subprocess.run(
        ["node", "-e", HARNESS, str(MAIN), RENDERER, str(document)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def document():
    folder = Path(tempfile.mkdtemp(prefix="mdv_main_"))
    path = folder / "doc.md"
    path.write_text("# hello", encoding="utf-8")
    yield path
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="module")
def report(document):
    return run_harness({"MARKDOWN_VIEWER_DESKTOP_TOKEN": TOKEN}, document)


def test_token_is_removed_from_the_environment_before_any_window_exists(report):
    assert report["hadTokenBefore"] is True
    assert report["tokenStillInEnv"] is False


def test_token_header_is_only_attached_for_the_backend_and_the_bundled_renderer(report):
    assert report["hookFilter"] == {"urls": ["http://localhost:5099/api/*"]}
    assert report["headerTrusted"]["X-MDV-Desktop-Token"] == TOKEN
    for key in ("headerForeign", "headerFileOutside", "headerNoFrame"):
        assert "X-MDV-Desktop-Token" not in report[key]


def test_without_a_token_no_header_hook_is_installed_and_the_user_is_warned(document):
    report = run_harness({}, document)
    assert report["hookFilter"] is None
    assert any("MARKDOWN_VIEWER_DESKTOP_TOKEN" in w for w in report["warnings"])


def test_new_windows_are_always_denied_and_only_safe_schemes_reach_the_system_browser(report):
    assert report["windowOpen"] == ["deny"] * 6
    assert report["opened"] == ["https://example.com/a", "mailto:a@b.c"]


def test_navigation_away_from_the_bundled_renderer_is_prevented(report):
    assert report["navTrusted"] is False
    assert report["navForeign"] == [True] * 5
    assert report["redirectForeign"] is True
    assert report["openedAfterNav"] == ["https://example.com/", "https://example.com/"]
    assert report["webviewPrevented"] is True


def test_every_ipc_channel_rejects_untrusted_senders(report):
    assert len(report["channels"]) == 9
    for label, results in report["untrusted"].items():
        assert not any(results.values()), f"{label}: {results}"


def test_trusted_ipc_still_works_and_validates_input(report):
    assert report["trustedRead"] == {"success": True, "content": "# hello"}
    for key in ("readBadType", "readEmpty", "readOutside"):
        assert report[key]["success"] is False


def test_clipboard_and_external_handlers_validate_input(report):
    assert report["clipboard"] == [False, False, True]
    assert report["clipboardWritten"] == ["ok"]
    assert report["external"] == [False, False, False, False, True, True]
    assert report["externalOpened"] == ["https://example.com/x", "mailto:a@b.c"]
