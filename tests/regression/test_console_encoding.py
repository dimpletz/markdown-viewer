"""Regression: CLI must not fail when the console encoding cannot represent emoji.

Original defect: ``mdview file.md`` printed ``\u2705 Rendered: ...`` to a CP1252 stdout,
raised UnicodeEncodeError *after* the HTML was written, and exited with code 2.
These tests run the real CLI in a subprocess with an explicit, restricted stream
encoding so they do not depend on the developer's terminal.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from markdown_viewer import cli

REPO_ROOT = Path(__file__).resolve().parents[2]
UNICODE_MARKDOWN = "# H\u00e9llo \u2705 \u65e5\u672c\u8a9e\n\nCaf\u00e9 \u2014 \U0001f4dd text\n"


def run_cli(args, encoding="cp1252", env_extra=None):
    """Run ``python -m markdown_viewer.cli`` with a fixed stdout/stderr encoding."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env.update(PYTHONUTF8="0", PYTHONIOENCODING=f"{encoding}:strict", PYTHONPATH=str(REPO_ROOT))
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "markdown_viewer.cli", *map(str, args)],
        capture_output=True,
        input=b"",  # closed pipe; NUL would report isatty() == True on Windows
        env=env,
        cwd=str(REPO_ROOT),
        timeout=120,
        check=False,
    )


@pytest.fixture()
def md_file(tmp_path):
    path = tmp_path / "doc.md"
    path.write_text(UNICODE_MARKDOWN, encoding="utf-8")
    return path


@pytest.mark.parametrize("encoding", ["cp1252", "ascii"])
def test_render_succeeds_with_restricted_stdout(md_file, tmp_path, encoding):  # RT-05, RT-11
    out = tmp_path / "out.html"
    result = run_cli([md_file, "--no-browser", "-o", out], encoding=encoding)

    assert result.returncode == 0, result.stderr.decode("ascii", "replace")
    assert b"UnicodeEncodeError" not in result.stderr
    assert result.stdout.decode(encoding).startswith("[OK] Rendered: ")
    assert out.is_file()


def test_redirected_stdout_to_file(md_file, tmp_path):  # RT-04
    out = tmp_path / "out.html"
    log = tmp_path / "stdout.txt"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env.update(PYTHONUTF8="0", PYTHONIOENCODING="cp1252:strict", PYTHONPATH=str(REPO_ROOT))
    with open(log, "wb") as handle:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "markdown_viewer.cli",
                str(md_file),
                "--no-browser",
                "-o",
                str(out),
            ],
            stdout=handle,
            input=b"",
            env=env,
            cwd=str(REPO_ROOT),
            timeout=120,
            check=False,
        )
    assert completed.returncode == 0
    assert "Rendered:" in log.read_text(encoding="cp1252")


def test_utf8_console_keeps_emoji(md_file, tmp_path):  # RT-01
    result = run_cli([md_file, "--no-browser", "-o", tmp_path / "o.html"], encoding="utf-8")
    assert result.returncode == 0
    assert result.stdout.decode("utf-8").startswith("\u2705 Rendered: ")


def test_unicode_markdown_content_is_intact(md_file, tmp_path):  # RT-10, RT-11
    out = tmp_path / "out.html"
    result = run_cli([md_file, "--no-browser", "-o", out])
    assert result.returncode == 0
    html = out.read_text(encoding="utf-8")
    for fragment in (
        "H\u00e9llo",
        "\u2705",
        "\u65e5\u672c\u8a9e",
        "Caf\u00e9 \u2014",
        "\U0001f4dd",
    ):
        assert fragment in html


def test_unicode_filename_and_output_path(tmp_path):  # RT-09
    src = tmp_path / "\u65e5\u672c\u8a9e_caf\u00e9.md"
    try:
        src.write_text(UNICODE_MARKDOWN, encoding="utf-8")
    except OSError:
        pytest.skip("filesystem does not support these filenames")
    out = tmp_path / "\u51fa\u529b.html"
    result = run_cli([src, "--no-browser", "-o", out])
    assert result.returncode == 0, result.stderr.decode("ascii", "replace")
    assert "\u65e5\u672c" in out.read_text(encoding="utf-8")
    assert b"\\u51fa\\u529b" in result.stdout  # unencodable chars are escaped, not lost


def test_missing_unicode_file_reports_error_without_crash(tmp_path):  # RT-12, RT-13
    missing = tmp_path / "\u65e5\u672c_missing.md"
    result = run_cli([missing, "--no-browser"])
    assert result.returncode == 1
    assert b"does not exist" in result.stdout
    assert b"\\u65e5\\u672c_missing.md" in result.stdout
    assert b"Traceback" not in result.stderr


def test_serve_stop_messages_with_restricted_stdout():  # RT-16
    result = run_cli(["--stop", "--port", "59999"])
    assert result.returncode == 0
    assert b"Traceback" not in result.stderr


def test_help_still_works():  # RT-16
    result = run_cli(["--help"], encoding="ascii")
    assert result.returncode == 0
    assert b"usage:" in result.stdout.lower()


def test_unrelated_io_failure_still_fails(md_file, tmp_path):  # RT-15
    out = tmp_path / "no_such_dir" / "out.html"
    result = run_cli([md_file, "--no-browser", "-o", out])
    assert result.returncode == 1
    assert b"[X] Error:" in result.stderr


def test_unicode_exception_message_stays_readable_on_stderr(md_file, tmp_path):  # RT-13
    out = tmp_path / "\u65e5\u672c_missing_dir" / "out.html"
    result = run_cli([md_file, "--no-browser", "-o", out])
    assert result.returncode == 1
    assert result.stdout == b""
    assert result.stderr.startswith(b"[X] Error: ")
    assert b"\\u65e5\\u672c_missing_dir" in result.stderr


def test_real_traceback_goes_to_stderr_only_and_is_well_formed(tmp_path):  # RT-12, RT-13
    broken = tmp_path / "broken.md"
    broken.write_bytes(b"# ok\n\xff\xfe invalid utf-8 \x80\n")
    result = run_cli([broken, "--no-browser", "-o", tmp_path / "o.html"])

    stderr = result.stderr.decode("cp1252")
    assert result.returncode == 2
    assert result.stdout == b""
    assert stderr.startswith("[X] Unexpected error: 'utf-8' codec can't decode")
    assert "Traceback (most recent call last):" in stderr
    assert stderr.rstrip("\n").splitlines()[-1].startswith("UnicodeDecodeError:")
    assert stderr.endswith("\n") and not stderr.endswith("\n\n")
    assert not (tmp_path / "o.html").exists()


class StrictStream:
    """In-process stand-in for a strict legacy-encoded console stream."""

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


def test_genuine_render_failure_reports_readable_error_and_exit_2(
    md_file, monkeypatch
):  # RT-12, RT-13
    out, err = StrictStream("cp1252"), StrictStream("cp1252")

    def boom(**_kwargs):
        raise RuntimeError("render exploded \u65e5\u672c \u2705")

    monkeypatch.setattr(cli, "render_markdown_file", boom)
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), "--no-browser"])
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    assert cli.main() == 2
    assert "[X] Unexpected error: render exploded \\u65e5\\u672c [OK]" in err.output
    assert "Traceback" in err.output
    assert out.output == ""


def test_main_does_not_replace_global_streams(md_file, tmp_path, monkeypatch):
    out, err = StrictStream("cp1252"), StrictStream("cp1252")
    monkeypatch.setattr(
        sys, "argv", ["mdview", str(md_file), "--no-browser", "-o", str(tmp_path / "o.html")]
    )
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    assert cli.main() == 0
    assert sys.stdout is out and sys.stderr is err
    assert out.encoding == "cp1252"


LOG_EMOJI_SNIPPET = (
    "import logging;"
    "logging.getLogger('markdown_viewer.exporters.word_exporter')"
    ".warning('\\u274c Image file not found: %s', 'caf\\u00e9 \\u65e5')"
)


@pytest.mark.parametrize("encoding", ["cp1252", "ascii"])
def test_real_process_logging_emoji_does_not_break_stderr(encoding):  # B3
    """Real stderr keeps backslashreplace, so emoji log records stay readable and exit is 0."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env.update(PYTHONUTF8="0", PYTHONIOENCODING=f"{encoding}:strict", PYTHONPATH=str(REPO_ROOT))
    result = subprocess.run(
        [sys.executable, "-c", LOG_EMOJI_SNIPPET],
        capture_output=True,
        input=b"",
        env=env,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0
    assert b"Logging error" not in result.stderr
    assert b"Image file not found: caf" in result.stderr
    assert b"\\u274c" in result.stderr


@pytest.mark.parametrize("raise_exceptions", [True, False])
def test_replaced_strict_stderr_logging_never_raises_or_changes_exit_code(
    md_file, monkeypatch, raise_exceptions
):  # B3
    """Documents stdlib behaviour: the record is dropped, nothing propagates, exit code holds."""
    import logging

    out, err = StrictStream("cp1252"), StrictStream("cp1252")
    monkeypatch.setattr(logging, "raiseExceptions", raise_exceptions)

    def render_with_log(**_kwargs):
        logging.getLogger("markdown_viewer.exporters.word_exporter").warning(
            "\u274c Failed: %s", "caf\u00e9 \u65e5"
        )
        return Path("rendered.html")

    monkeypatch.setattr(cli, "render_markdown_file", render_with_log)
    monkeypatch.setattr(sys, "argv", ["mdview", str(md_file), "--no-browser"])
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    assert cli.main() == 0
    assert out.output == "[OK] Rendered: rendered.html\n"
