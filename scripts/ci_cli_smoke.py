#!/usr/bin/env python
"""Smoke-test the *installed* ``mdview`` command under restricted console encodings.

Run it after ``pip install .``. Everything executes from a temporary working directory and the
script refuses to continue if ``markdown_viewer`` would be imported from the repository checkout,
so the packaged install (not the source tree) is what gets exercised.

Output of this script is plain ASCII so that it also works on legacy-code-page consoles.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
UNICODE_MARKDOWN = "# H\u00e9llo \u2705 \u65e5\u672c\u8a9e\n\nCaf\u00e9 \u2014 text\n"
CONTENT_FRAGMENTS = ("H\u00e9llo", "\u2705", "\u65e5\u672c\u8a9e", "Caf\u00e9 \u2014")
TIMEOUT_SECONDS = 120


class Smoke:
    """Collects check results and prints them as ASCII."""

    def __init__(self) -> None:
        self.failures: List[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        status = "PASS" if condition else "FAIL"
        print(f"[{status}] {name}" + (f" -- {detail}" if detail and not condition else ""))
        if not condition:
            self.failures.append(name)


KEEP_PYTHONPATH = False  # set by --keep-pythonpath for installs made with ``pip --target``


def clean_env(**extra: str) -> Dict[str, str]:
    dropped = ("PYTHONUTF8", "PYTHONIOENCODING", "LC_ALL", "LANG") + (
        () if KEEP_PYTHONPATH else ("PYTHONPATH",)
    )
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env.update(extra)
    return env


def run_mdview(
    mdview: str,
    args: Sequence[object],
    cwd: Path,
    env: Dict[str, str],
    stdout_file: Optional[Path] = None,
) -> Tuple[int, bytes, bytes]:
    """Run mdview with an empty, non-tty stdin; optionally redirect stdout to a file."""
    command = [mdview, *map(str, args)]
    if stdout_file is None:
        done = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=b"",
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        return done.returncode, done.stdout, done.stderr
    with open(stdout_file, "wb") as handle:
        done = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=b"",
            stdout=handle,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    return done.returncode, stdout_file.read_bytes(), done.stderr


def ascii_safe(data: bytes, limit: int = 160) -> str:
    return ascii(data.decode("utf-8", "replace")[:limit])


def verify_install_is_not_the_checkout(smoke: Smoke, workdir: Path) -> str:
    probe = "import markdown_viewer, sys; sys.stdout.write(markdown_viewer.__file__ + '|' + markdown_viewer.__version__)"
    done = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=workdir,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    location, _, version = done.stdout.partition("|")
    in_checkout = REPO_ROOT in Path(location).resolve().parents if location else True
    smoke.check(
        "markdown_viewer imported from the installed package, not the checkout",
        done.returncode == 0 and not in_checkout,
        ascii(location),
    )
    return version


def main() -> int:
    global KEEP_PYTHONPATH  # pylint: disable=global-statement
    KEEP_PYTHONPATH = "--keep-pythonpath" in sys.argv[1:]
    smoke = Smoke()
    mdview = shutil.which("mdview")
    smoke.check("mdview executable is on PATH", mdview is not None)
    if mdview is None:
        return 1

    with tempfile.TemporaryDirectory(prefix="mdview-smoke-") as tmp:
        work = Path(tmp)
        installed_version = verify_install_is_not_the_checkout(smoke, work)

        doc = work / "doc.md"
        doc.write_text(UNICODE_MARKDOWN, encoding="utf-8")
        broken = work / "broken.md"
        broken.write_bytes(b"# ok\n\xff\xfe\x80\n")

        code, out, _ = run_mdview(mdview, ["--version"], work, clean_env())
        smoke.check(
            "--version reports the installed version",
            code == 0 and installed_version in out.decode("utf-8", "replace"),
            ascii_safe(out),
        )

        digests = {}
        for encoding in ("utf-8", "cp1252", "ascii"):
            target = work / f"out_{encoding}.html"
            env = clean_env(PYTHONUTF8="0", PYTHONIOENCODING=f"{encoding}:strict")
            code, out, err = run_mdview(mdview, [doc, "--no-browser", "-o", target], work, env)
            expected = "\u2705 Rendered: " if encoding == "utf-8" else "[OK] Rendered: "
            smoke.check(
                f"render succeeds with {encoding} stdout",
                code == 0 and target.is_file(),
                f"exit={code} err={ascii_safe(err)}",
            )
            smoke.check(
                f"{encoding} console message",
                out.decode(encoding, "replace").startswith(expected),
                ascii_safe(out),
            )
            if target.is_file():
                digests[encoding] = hashlib.sha256(target.read_bytes()).hexdigest()

        html = (
            (work / "out_ascii.html").read_text(encoding="utf-8")
            if (work / "out_ascii.html").is_file()
            else ""
        )
        smoke.check(
            "Unicode Markdown content is intact in the generated HTML",
            all(f in html for f in CONTENT_FRAGMENTS),
        )
        smoke.check(
            "HTML is byte-identical across console encodings",
            len(set(digests.values())) == 1 and len(digests) == 3,
        )

        redirected = work / "redirected.txt"
        code, out, _ = run_mdview(
            mdview,
            [doc, "--no-browser", "-o", work / "r.html"],
            work,
            clean_env(PYTHONUTF8="0", PYTHONIOENCODING="cp1252:strict"),
            stdout_file=redirected,
        )
        smoke.check(
            "redirected stdout (file) works", code == 0 and b"Rendered:" in out, ascii_safe(out)
        )

        if os.name != "nt":
            code, out, _ = run_mdview(
                mdview,
                [doc, "--no-browser", "-o", work / "c.html"],
                work,
                clean_env(PYTHONUTF8="0", LC_ALL="C", LANG="C"),
            )
            smoke.check(
                "C/POSIX locale works", code == 0 and (work / "c.html").is_file(), ascii_safe(out)
            )

        unicode_src = work / "\u65e5\u672c\u8a9e_caf\u00e9.md"
        unicode_out = work / "\u51fa\u529b.html"
        try:
            unicode_src.write_text(UNICODE_MARKDOWN, encoding="utf-8")
        except OSError:
            print("[SKIP] filesystem does not support Unicode file names")
        else:
            code, out, err = run_mdview(
                mdview,
                [unicode_src, "--no-browser", "-o", unicode_out],
                work,
                clean_env(PYTHONUTF8="0", PYTHONIOENCODING="ascii:strict"),
            )
            smoke.check(
                "Unicode file name and output path with ASCII stdout",
                code == 0 and unicode_out.is_file(),
                f"exit={code} err={ascii_safe(err)}",
            )
            smoke.check(
                "Unicode path is escaped, not lost, in the message",
                b"\\u51fa\\u529b" in out,
                ascii_safe(out),
            )

        code, out, _ = run_mdview(
            mdview, [doc], work, clean_env(PYTHONUTF8="0", PYTHONIOENCODING="cp1252:strict")
        )
        smoke.check(
            "non-interactive render without -o",
            code == 0 and (work / "doc.html").is_file(),
            ascii_safe(out),
        )

        ascii_env = clean_env(PYTHONUTF8="0", PYTHONIOENCODING="ascii:strict")
        code, out, err = run_mdview(
            mdview, [work / "\u65e5_missing.md", "--no-browser"], work, ascii_env
        )
        smoke.check(
            "missing file: exit 1 and readable message",
            code == 1 and b"does not exist" in out and b"Traceback" not in err,
            f"exit={code}",
        )

        code, out, err = run_mdview(
            mdview,
            [broken, "--no-browser", "-o", work / "b.html"],
            work,
            clean_env(PYTHONUTF8="0", PYTHONIOENCODING="cp1252:strict"),
        )
        smoke.check(
            "genuine rendering failure: exit 2 with message on stderr",
            code == 2 and out == b"" and b"[X] Unexpected error" in err and b"Traceback" in err,
            f"exit={code}",
        )

        code, _, err = run_mdview(
            mdview, [doc, "--no-browser", "-o", work / "no_such_dir" / "x.html"], work, ascii_env
        )
        smoke.check(
            "unwritable output path: exit 1", code == 1 and b"[X] Error" in err, f"exit={code}"
        )

        code, out, _ = run_mdview(mdview, ["--help"], work, ascii_env)
        smoke.check("--help works with ASCII stdout", code == 0 and b"usage:" in out.lower())
        code, out, _ = run_mdview(
            mdview,
            ["--stop", "--port", "59998"],
            work,
            clean_env(PYTHONUTF8="0", PYTHONIOENCODING="cp1252:strict"),
        )
        smoke.check("--stop with no server running", code == 0, ascii_safe(out))

    print(
        f"\n{'FAILED: ' + ', '.join(smoke.failures) if smoke.failures else 'All smoke checks passed'}"
    )
    return 1 if smoke.failures else 0


if __name__ == "__main__":
    sys.exit(main())
