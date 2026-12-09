"""Console output of the modified CLI/setup paths on strict legacy-encoded streams.

Everything that would start a server, open a browser, send mail or touch the network is
mocked. Streams are strict (they raise on unencodable text), so any bare ``print`` that
slipped back into these paths fails the test.
"""

# pylint: disable=redefined-outer-name,import-outside-toplevel

import argparse
import builtins
import http.client
import io
import os
import subprocess
import sys
import time
import types
import webbrowser
from pathlib import Path
from unittest.mock import patch

import pytest

from markdown_viewer import cli
from markdown_viewer import setup as install_script

JP = "\u65e5\u672c"  # not representable in cp1252 or ascii


class StrictStream:
    """Text stream that, like a legacy console pipe, raises on unencodable text."""

    def __init__(self, encoding):
        self.encoding = encoding
        self.parts = []

    def write(self, text):
        self.parts.append(text.encode(self.encoding))

    def isatty(self):
        return False

    def flush(self):
        pass

    @property
    def output(self):
        return b"".join(self.parts).decode(self.encoding)


class FakeStdin(io.StringIO):
    def __init__(self, tty=False):
        super().__init__("")
        self._tty = tty

    def isatty(self):
        return self._tty


@pytest.fixture(params=["cp1252", "ascii"])
def streams(request, monkeypatch):
    """Return ``activate()``; call it inside the test body to install strict streams.

    pytest's capture re-installs sys.stdout/sys.stderr at the start of each test phase,
    so patching in fixture setup would be overwritten before the test body runs.
    """

    def activate():
        out, err = StrictStream(request.param), StrictStream(request.param)
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", err)
        monkeypatch.setattr(sys, "stdin", FakeStdin())
        return out, err

    return activate


@pytest.fixture()
def fake_server(monkeypatch, tmp_path):
    """Replace HTTP probing, process spawning and browser launching."""
    state = types.SimpleNamespace(
        up=False, head_status=200, popen_calls=[], opened=[], start_brings_up=True
    )

    class FakeConnection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, _method, _path):
            if not state.up:
                raise OSError("connection refused")

        def getresponse(self):
            return types.SimpleNamespace(status=state.head_status)

        def close(self):
            pass

    def fake_popen(cmd, **_kwargs):
        state.popen_calls.append(cmd)
        state.up = state.up or state.start_brings_up

    monkeypatch.setattr(http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(os, "startfile", state.opened.append, raising=False)
    monkeypatch.setattr(webbrowser, "open", state.opened.append)
    monkeypatch.setattr("markdown_viewer.server.pid_file_path", lambda _p: tmp_path / "none.pid")
    return state


# --- _open_flask_dashboard ------------------------------------------------------------


def test_dashboard_start_and_open_messages(streams, fake_server):
    out, _ = streams()
    cli._open_flask_dashboard(port=5000)
    assert "Starting server on port 5000...\n" in out.output
    assert "Opening dashboard: http://localhost:5000/\n" in out.output
    assert fake_server.popen_calls and fake_server.opened == ["http://localhost:5000/"]


def test_dashboard_reuses_running_server(streams, fake_server):
    out, _ = streams()
    fake_server.up = True
    cli._open_flask_dashboard(port=5000)
    assert "Starting server" not in out.output
    assert not fake_server.popen_calls


def test_dashboard_server_start_failure_message(streams, fake_server):
    out, _ = streams()
    fake_server.start_brings_up = False
    cli._open_flask_dashboard(port=5000)
    assert out.output.startswith("Starting server on port 5000...\n[X] Server failed to start.")
    assert "Try: pip install markdown-viewer-app" in out.output
    assert not fake_server.opened


def test_dashboard_flask_missing_message(streams, fake_server, monkeypatch):
    out, _ = streams()
    monkeypatch.setitem(sys.modules, "flask", None)
    cli._open_flask_dashboard(port=5000)
    assert out.output.startswith("[X] Flask is not installed")
    assert not fake_server.popen_calls


def test_dashboard_explicit_browser_is_used(streams, fake_server):
    controller = types.SimpleNamespace(open=fake_server.opened.append)
    fake_server.up = True
    with patch.object(webbrowser, "get", return_value=controller):
        cli._open_flask_dashboard(port=5000, browser="firefox")
    assert fake_server.opened == ["http://localhost:5000/"]


# --- _open_in_flask_app ---------------------------------------------------------------


def test_open_in_flask_app_outdated_server_messages(streams, fake_server, tmp_path):
    out, _ = streams()
    fake_server.up = True
    fake_server.head_status = 404
    cli._open_in_flask_app(tmp_path / f"{JP}.md", port=5000)
    lines = out.output.splitlines()
    assert lines[0] == "[!]  Outdated server detected on port 5000, restarting..."
    assert lines[1] == "Starting server on port 5000..."
    assert lines[2].startswith("Opening http://localhost:5000?file=")
    assert "%E6%97%A5%E6%9C%AC" in lines[2]  # percent-encoded, so always encodable


def test_open_in_flask_app_server_failure_message(streams, fake_server, tmp_path):
    out, _ = streams()
    fake_server.start_brings_up = False
    cli._open_in_flask_app(tmp_path / "a.md", port=5000)
    assert "[X] Server failed to start." in out.output
    assert not fake_server.opened


def test_open_in_flask_app_flask_missing_message(streams, fake_server, tmp_path, monkeypatch):
    out, _ = streams()
    monkeypatch.setitem(sys.modules, "flask", None)
    cli._open_in_flask_app(tmp_path / "a.md", port=5000)
    assert out.output.startswith("[X] Flask is not installed")
    assert "poetry run mdview <file>" in out.output


# --- _stop_server ---------------------------------------------------------------------


def test_stop_server_http_message(streams, fake_server):
    out, _ = streams()
    fake_server.up = True
    assert cli._stop_server(port=5000) == 0
    assert out.output == "[OK] Server on port 5000 stopped.\n"


def test_stop_server_pid_failure_goes_to_stderr(streams, fake_server, tmp_path):
    out, err = streams()
    pid_file = tmp_path / "p.pid"
    pid_file.write_text("123", encoding="utf-8")
    with (
        patch("markdown_viewer.server.pid_file_path", lambda _p: pid_file),
        patch.object(os, "kill", side_effect=OSError(f"denied {JP}")),
    ):
        assert cli._stop_server(port=5000) == 1
    assert err.output == "[X] Failed to stop server: denied \\u65e5\\u672c\n"
    assert out.output == ""


def test_stop_server_pid_success_message(streams, fake_server, tmp_path):
    out, _ = streams()
    pid_file = tmp_path / "p.pid"
    pid_file.write_text("123", encoding="utf-8")
    with (
        patch("markdown_viewer.server.pid_file_path", lambda _p: pid_file),
        patch.object(os, "kill"),
    ):
        assert cli._stop_server(port=5000) == 0
    assert out.output == "[OK] Server (PID 123) stopped.\n"


# --- share_via_email / export messages ------------------------------------------------


def test_share_via_email_instructions(streams, fake_server, tmp_path):
    out, _ = streams()
    attachment = tmp_path / f"{JP}.pdf"
    cli.share_via_email(Path("caf\u00e9.md"), attachment, "PDF")
    lines = out.output.splitlines()
    assert lines[1] == "[mail] Email client opened!"
    assert lines[2].startswith("[attachment] Please manually attach: ")
    assert lines[2].endswith("\\u65e5\\u672c.pdf")
    assert fake_server.opened and fake_server.opened[0].startswith("mailto:")


@pytest.mark.parametrize(
    "flag, patched, kind",
    [("--export-pdf", "export_to_pdf", "PDF"), ("--export-word", "export_to_word", "Word")],
)
def test_main_export_success_message(streams, monkeypatch, tmp_path, flag, patched, kind):
    out, _ = streams()
    md_file = tmp_path / "a.md"
    md_file.write_text("# t", encoding="utf-8")
    target = tmp_path / f"{JP}.out"
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), flag])
    with patch.object(cli, patched, return_value=target):
        assert cli.main() == 0
    escaped_target = str(target).replace(JP, "\\u65e5\\u672c")
    assert out.output == f"[OK] Exported to {kind}: {escaped_target}\n"


def test_main_serve_ignores_file_note(streams, monkeypatch, tmp_path):
    out, _ = streams()
    monkeypatch.setattr(sys, "argv", ["mdview", str(tmp_path / "a.md"), "--serve"])
    with patch.object(cli, "_open_flask_dashboard") as dashboard:
        assert cli.main() == 0
    dashboard.assert_called_once()
    assert out.output == (
        "Note: --serve opens the file-picker dashboard; the file argument is ignored.\n"
    )


def test_main_usage_when_non_interactive_without_file(streams, monkeypatch):
    out, _ = streams()
    monkeypatch.setattr(sys, "argv", ["mdview"])
    assert cli.main() == 1
    assert out.output.splitlines()[:2] == ["Usage: mdview <file.md>", "Example: mdview README.md"]


# --- main() error handlers -------------------------------------------------------------


@pytest.mark.parametrize(
    "error, code, fragment",
    [
        (ImportError(f"missing {JP}"), 1, "[X] Error: missing \\u65e5\\u672c\n"),
        (FileNotFoundError(f"gone {JP}"), 1, "[X] Error: gone \\u65e5\\u672c\n"),
        (KeyboardInterrupt(), 0, "\nCancelled.\n"),
    ],
)
def test_main_handled_errors_report_on_stderr(
    streams, monkeypatch, tmp_path, error, code, fragment
):
    out, err = streams()
    md_file = tmp_path / "a.md"
    md_file.write_text("# t", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), "--no-browser"])
    with patch.object(cli, "render_markdown_file", side_effect=error):
        assert cli.main() == code
    assert err.output == fragment
    assert out.output == ""


def test_main_unexpected_error_traceback_on_strict_stderr(streams, monkeypatch, tmp_path):
    out, err = streams()
    md_file = tmp_path / "a.md"
    md_file.write_text("# t", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), "--no-browser"])
    with patch.object(cli, "render_markdown_file", side_effect=RuntimeError(f"bad {JP} \u2705")):
        assert cli.main() == 2
    lines = err.output.splitlines()
    assert lines[0] == "[X] Unexpected error: bad \\u65e5\\u672c [OK]"
    assert lines[1] == "Traceback (most recent call last):"
    assert lines[-1] == "RuntimeError: bad \\u65e5\\u672c [OK]"
    assert err.output.endswith("\n") and not err.output.endswith("\n\n")
    assert out.output == ""


# --- _resolve_file messages ------------------------------------------------------------


def make_args(value):
    return argparse.Namespace(file=value)


def test_resolve_file_url_message_keeps_supported_dash(streams):
    out, _ = streams()
    assert cli._resolve_file(make_args(f"https://{JP}.example/a.md")) == 1
    dash = "\u2014" if out.encoding == "cp1252" else "-"
    assert out.output.startswith(f"Only local markdown files are supported {dash} 'https://")
    assert "\\u65e5\\u672c.example" in out.output


@pytest.mark.parametrize(
    "name, message",
    [
        (f"{JP}", "is a directory"),
        (f"{JP}_noext", "has no file extension"),
        (f"{JP}.txt", "has an unsupported extension"),
        (f"{JP}.md", "does not exist"),
    ],
)
def test_resolve_file_validation_messages(streams, tmp_path, name, message):
    out, _ = streams()
    if message == "is a directory":
        (tmp_path / name).mkdir()
    assert cli._resolve_file(make_args(str(tmp_path / name))) == 1
    assert message in out.output
    assert "\\u65e5\\u672c" in out.output


def test_resolve_file_usage_when_no_file_and_non_interactive(streams):
    out, _ = streams()
    assert cli._resolve_file(make_args(None)) == 1
    assert out.output.splitlines() == [
        "Usage: mdview <file.md>",
        "Example: mdview README.md",
        "         mdview C:\\docs\\report.md",
    ]


def test_main_rendered_and_opened_message(streams, monkeypatch, tmp_path):
    out, _ = streams()
    md_file = tmp_path / "a.md"
    md_file.write_text("# t", encoding="utf-8")
    target = tmp_path / "out.html"
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), "-o", str(target)])
    with patch.object(cli, "render_markdown_file", return_value=target) as render:
        assert cli.main() == 0
    assert render.call_args.kwargs["open_browser"] is True
    assert out.output == f"[OK] Rendered and opened: {target}\n"


def test_resolve_file_interactive_prompts(streams, monkeypatch):
    out, _ = streams()
    monkeypatch.setattr(sys, "stdin", FakeStdin(tty=True))
    answers = iter(["", f"{JP}/", EOFError()])

    def fake_input(_prompt=""):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(builtins, "input", fake_input)
    assert cli._resolve_file(make_args(None)) == 0
    assert "No file entered. Please try again." in out.output
    assert "Error: no filename in '\\u65e5\\u672c/'." in out.output
    assert out.output.endswith("\nCancelled.\n")


# --- setup.py output --------------------------------------------------------------------


@pytest.fixture()
def electron_dir(monkeypatch, tmp_path):
    (tmp_path / "markdown_viewer" / "electron").mkdir(parents=True)
    monkeypatch.setattr(install_script, "__file__", str(tmp_path / "setup.py"))
    return tmp_path


def test_setup_all_steps_succeed(streams, electron_dir):
    out, _ = streams()
    with patch.object(install_script, "run_command", return_value=True):
        install_script.main()
    assert "[OK] Electron dependencies installed" in out.output
    assert "[OK] All dependencies installed successfully!" in out.output


def test_setup_warnings_when_installs_fail(streams, electron_dir):
    out, _ = streams()
    results = iter([False, True, False])  # playwright, npm --version, npm install
    with patch.object(install_script, "run_command", side_effect=lambda *a, **k: next(results)):
        install_script.main()
    assert "[!]  Warning: Playwright browsers not installed" in out.output
    assert "[!]  Warning: Electron dependencies not installed" in out.output
    assert "[!]  Setup completed with warnings:" in out.output


def test_setup_warns_when_npm_or_electron_dir_missing(streams, electron_dir, tmp_path):
    out, _ = streams()
    results = iter([True, False])  # playwright ok, npm missing
    with patch.object(install_script, "run_command", side_effect=lambda *a, **k: next(results)):
        install_script.main()
    assert "[!]  npm not found - Electron GUI will not be available" in out.output


def test_setup_electron_directory_missing_warning(streams, monkeypatch, tmp_path):
    out, _ = streams()
    monkeypatch.setattr(install_script, "__file__", str(tmp_path / f"{JP}" / "setup.py"))
    with patch.object(install_script, "run_command", return_value=True):
        install_script.main()
    assert "[!]  Electron directory not found: " in out.output
    assert "\\u65e5\\u672c" in out.output


def test_setup_run_command_error_messages_with_unicode(streams):
    out, _ = streams()
    with patch.object(subprocess, "run", side_effect=FileNotFoundError()):
        assert install_script.run_command([f"{JP}-tool"], description="x") is False
    error = subprocess.CalledProcessError(1, [f"{JP}-tool"])
    with patch.object(subprocess, "run", side_effect=error):
        assert install_script.run_command([f"{JP}-tool"], description="Install") is False
    assert "[X] Error: \\u65e5\\u672c-tool not found!" in out.output
    assert "[X] Error: Install failed!" in out.output
    assert "Error: Command '['\\u65e5\\u672c-tool']' returned non-zero exit status 1." in out.output
