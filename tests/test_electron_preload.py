"""Loads the Electron preload under Node with a sandbox-like ``require``.

A sandboxed preload can only ``require("electron")``. The harness below fails the
load if the preload asks for anything else (``path``, ``fs``, ...) and exposes what
``contextBridge.exposeInMainWorld`` registered so the tests can call it.
"""

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

PRELOAD = Path(__file__).resolve().parents[1] / "markdown_viewer" / "electron" / "preload.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")

HARNESS = r"""
const Module = require("module");
const calls = [];
const exposed = {};
const listeners = [];
const electron = {
  contextBridge: { exposeInMainWorld: (name, api) => { exposed[name] = api; } },
  ipcRenderer: {
    invoke: (channel, ...args) => { calls.push([channel, ...args]); return Promise.resolve({ success: true }); },
    on: (channel) => { listeners.push(channel); },
    removeListener: () => {},
  },
};
const sandboxRequire = (name) => {
  if (name === "electron") return electron;
  throw new Error("sandboxed preload cannot require " + name);
};
const source = require("fs").readFileSync(process.argv[1], "utf8");
const wrapper = new Function("require", "process", "console", "module", source);
wrapper(sandboxRequire, process, { error() {} }, { exports: {} });

const run = async () => {
  const out = {};
  const p = exposed.path;
  out.path = {
    basenameWin: p.basename("C:\\docs\\a.md"),
    basenamePosix: p.basename("/docs/a.md"),
    basenameExt: p.basename("/docs/a.md", ".md"),
    basenameTrailing: p.basename("/docs/dir/"),
    dirnameWin: p.dirname("C:\\docs\\a.md"),
    dirnameRoot: p.dirname("/a.md"),
    dirnameDriveRoot: p.dirname("C:\\a.md"),
    dirnameBare: p.dirname("a.md"),
    extname: p.extname("/docs/a.tar.gz"),
    extnameDotfile: p.extname("/docs/.hidden"),
    extnameNone: p.extname("/docs/readme"),
    joinCollapses: p.join("a", "", "b//c").replace(/[\\/]/g, "|"),
  };
  const api = exposed.electronAPI;
  const errorOf = (fn) => { try { fn(); return null; } catch (e) { return e.message; } };
  out.badInvoke = errorOf(() => api.invoke("anything-else"));
  out.badOn = errorOf(() => api.on("anything-else", () => {}));
  api.on("open-file", () => {});
  out.listeners = listeners;
  await api.invoke("read-file", "x.md");
  await api.clipboard.writeText(42);
  await api.shell.openExternal("https://example.com/a b");
  out.badProtocols = [];
  for (const url of ["javascript:alert(1)", "file:///C:/Windows/win.ini", "not a url"]) {
    out.badProtocols.push(await api.shell.openExternal(url).then(() => "resolved", () => "rejected"));
  }
  out.calls = calls;
  out.exposedKeys = Object.keys(exposed).sort();
  out.apiKeys = Object.keys(api).sort();
  out.backendPort = api.backendPort;
  out.everyStringInApi = JSON.stringify(Object.values(api).filter((v) => typeof v !== "function"));
  console.log(JSON.stringify(out));
};
run();
"""


def run_preload(env_extra: dict = None) -> dict:
    """Run the harness (optionally with extra environment variables) and return its JSON report."""
    env = dict(os.environ, **(env_extra or {}))
    completed = subprocess.run(
        ["node", "-e", HARNESS, str(PRELOAD)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.fixture(scope="module")
def preload_result() -> dict:
    """Run the harness once and return its JSON report."""
    return run_preload()


def test_preload_loads_with_only_electron_available(preload_result):
    assert preload_result["exposedKeys"] == ["electronAPI", "path"]


def test_preload_does_not_expose_node_primitives(preload_result):
    assert "fs" not in preload_result["apiKeys"]
    assert "Buffer" not in preload_result["apiKeys"]


def test_environment_access_is_not_exposed_and_only_the_port_is(preload_result):
    assert "getEnv" not in preload_result["apiKeys"]
    assert preload_result["apiKeys"] == [
        "backendPort",
        "clipboard",
        "invoke",
        "on",
        "platform",
        "shell",
    ]


def test_secrets_in_the_environment_cannot_be_read_through_the_bridge():
    canaries = {
        name: uuid.uuid4().hex
        for name in ("MARKDOWN_VIEWER_DESKTOP_TOKEN", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY")
    }
    result = run_preload(canaries)
    for value in canaries.values():
        assert value not in result["everyStringInApi"]
        assert value not in json.dumps(result)


@pytest.mark.parametrize(
    ("configured", "expected"),
    [("8080", 8080), (None, 5000), ("abc", 5000), ("0", 5000), ("70000", 5000), ("5000;x", 5000)],
)
def test_backend_port_is_validated_before_exposure(configured, expected):
    env = {"BACKEND_PORT": configured} if configured is not None else {}
    base = {k: v for k, v in os.environ.items() if k != "BACKEND_PORT"}
    completed = subprocess.run(
        ["node", "-e", HARNESS, str(PRELOAD)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
        env={**base, **env},
    )
    assert json.loads(completed.stdout)["backendPort"] == expected


def test_path_helpers_handle_windows_and_posix_paths(preload_result):
    path = preload_result["path"]
    assert path["basenameWin"] == "a.md"
    assert path["basenamePosix"] == "a.md"
    assert path["basenameExt"] == "a"
    assert path["basenameTrailing"] == "dir"
    assert path["dirnameWin"] == "C:\\docs"
    assert path["dirnameRoot"] == "/"
    assert path["dirnameDriveRoot"] == "C:\\"
    assert path["dirnameBare"] == "."
    assert path["extname"] == ".gz"
    assert path["extnameDotfile"] == ""
    assert path["extnameNone"] == ""
    assert path["joinCollapses"] == "a|b|c"


def test_unknown_channels_are_rejected(preload_result):
    assert "Invalid IPC channel" in preload_result["badInvoke"]
    assert "Invalid event channel" in preload_result["badOn"]
    assert preload_result["listeners"] == ["open-file"]


def test_clipboard_and_external_links_go_through_ipc(preload_result):
    assert preload_result["calls"] == [
        ["read-file", "x.md"],
        ["write-clipboard", "42"],
        ["open-external", "https://example.com/a%20b"],
    ]


def test_dangerous_url_schemes_never_reach_ipc(preload_result):
    assert preload_result["badProtocols"] == ["rejected"] * 3
    assert all(
        call[0] != "open-external" or "javascript" not in call[1]
        for call in preload_result["calls"]
    )
