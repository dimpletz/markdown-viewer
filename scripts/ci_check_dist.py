#!/usr/bin/env python
"""Inspect built release artefacts (wheel and sdist) and verify SHA-256 checksum files.

Usage:
    ci_check_dist.py inspect DIST_DIR          # content, metadata and version checks
    ci_check_dist.py checksums DIST_DIR OUT    # write OUT (sha256sum format) for every file
    ci_check_dist.py verify SUMS_FILE          # verify files listed in SUMS_FILE (cwd-relative)

Exit status is non-zero when any check fails, so it can gate a CI job.
"""

from __future__ import annotations

import email
import hashlib
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_AUTHOR = "Ofelia B Webb"
FORBIDDEN_PATH = re.compile(
    r"(^|/)(node_modules|__pycache__|htmlcov|\.git|\.venv[^/]*|venv|logs|dist)(/|$)"
    r"|\.(map|pyc|pem|key|pfx|p12|coverage)$"
    r"|(^|/)\.env(\.|$)"
    r"|launch_check|dbg_net|dbg_renderer|electron_e2e|mdv_e2e|mdv_smoke",
    re.IGNORECASE,
)
ALLOWED_EXISTING_FILES = {"markdown_viewer/electron/check_cov.py"}  # pre-existing helper
SECRET_PATTERN = re.compile(
    r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY|xox[baprs]-[A-Za-z0-9-]{10,}"
)
TEXT_SUFFIXES = (".py", ".js", ".json", ".md", ".html", ".css", ".toml", ".txt", ".yml", ".yaml")


def project() -> dict:
    """The [tool.poetry] table of pyproject.toml."""
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["poetry"]


def wheel_members(path: Path) -> Dict[str, bytes]:
    """All files of a wheel."""
    with zipfile.ZipFile(path) as archive:
        return {n: archive.read(n) for n in archive.namelist() if not n.endswith("/")}


def sdist_members(path: Path) -> Dict[str, bytes]:
    """All files of an sdist, without the leading ``name-version/`` directory."""
    members: Dict[str, bytes] = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive.getmembers():
            if member.isfile():
                members[member.name.split("/", 1)[1]] = archive.extractfile(member).read()
    return members


def check_members(label: str, members: Dict[str, bytes], version: str) -> List[str]:
    """Content checks shared by the wheel and the sdist."""
    problems = []
    for name, data in members.items():
        if name in ALLOWED_EXISTING_FILES:
            continue
        if FORBIDDEN_PATH.search(name):
            problems.append(f"{label}: unexpected file {name}")
        if name.endswith(TEXT_SUFFIXES) and SECRET_PATTERN.search(data.decode("utf-8", "ignore")):
            problems.append(f"{label}: secret-like content in {name}")
    if "package.json" in members:
        problems.append(f"{label}: unexpected root package.json")
    for required in (
        "markdown_viewer/desktop_auth.py",
        "markdown_viewer/electron/main.js",
        "markdown_viewer/electron/preload.js",
        "markdown_viewer/electron/package.json",
        "markdown_viewer/electron/package-lock.json",
        "markdown_viewer/electron/renderer/vendor/VENDOR_MANIFEST.json",
    ):
        if required not in members:
            problems.append(f"{label}: missing {required}")
    for name in (
        "markdown_viewer/electron/package.json",
        "markdown_viewer/electron/package-lock.json",
    ):
        if name in members and json.loads(members[name])["version"] != version:
            problems.append(f"{label}: {name} is not version {version}")
    init = members.get("markdown_viewer/__init__.py", b"").decode("utf-8")
    if f'__version__ = "{version}"' not in init:
        problems.append(f"{label}: markdown_viewer/__init__.py is not version {version}")
    return problems


def check_metadata(label: str, text: str, version: str) -> List[str]:
    """Core-metadata checks (wheel METADATA or sdist PKG-INFO)."""
    meta = email.message_from_string(text)
    requires = meta.get_all("Requires-Dist") or []
    expectations = {
        "Name": "markdown-viewer-app",
        "Version": version,
        "Author": EXPECTED_AUTHOR,
        "License": "MIT",
        "Requires-Python": ">=3.11.5,<3.15",
    }
    problems = [
        f"{label}: {key} is {meta.get(key)!r}, expected {want!r}"
        for key, want in expectations.items()
        if meta.get(key) != want
    ]
    if meta.get("Maintainer") or meta.get("Maintainer-email"):
        problems.append(f"{label}: unexpected Maintainer metadata")
    for banned in ("pillow", "urllib3"):
        if any(r.lower().startswith(banned) for r in requires):
            problems.append(f"{label}: {banned} must not be a runtime dependency")
    if re.search(r"co-authored-by|copilot|claude|chatgpt|openai", text, re.IGNORECASE):
        problems.append(f"{label}: AI attribution text found in metadata")
    return problems


def inspect(dist: Path) -> List[str]:
    """Inspect every artefact in *dist*."""
    version = project()["version"]
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    problems: List[str] = []
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected exactly one wheel and one sdist, found {len(wheels)} and {len(sdists)}"]
    expected = f"markdown_viewer_app-{version}"
    for path in (wheels[0], sdists[0]):
        if not path.name.startswith(expected):
            problems.append(f"{path.name} does not carry version {version}")
    members = wheel_members(wheels[0])
    problems += check_members("wheel", members, version)
    metadata = next(n for n in members if n.endswith(".dist-info/METADATA"))
    problems += check_metadata("wheel", members[metadata].decode("utf-8"), version)
    smembers = sdist_members(sdists[0])
    problems += check_members("sdist", smembers, version)
    problems += check_metadata("sdist", smembers["PKG-INFO"].decode("utf-8"), version)
    return problems


def sha256(path: Path) -> str:
    """SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_checksums(files: Iterable[Path], out: Path) -> None:
    """Write ``<sha256>  <name>`` lines (the sha256sum format)."""
    lines = [f"{sha256(f)}  {f.name}" for f in sorted(files)]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify(sums: Path) -> List[str]:
    """Verify the files named in *sums*, resolved relative to the sums file."""
    problems = []
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        target = sums.parent / name
        if not target.is_file():
            problems.append(f"missing {name}")
        elif sha256(target) != digest:
            problems.append(f"checksum mismatch for {name}")
    return problems


def main(argv: List[str]) -> int:
    """Command-line entry point."""
    if len(argv) >= 3 and argv[1] == "inspect":
        problems = inspect(Path(argv[2]))
    elif len(argv) == 4 and argv[1] == "checksums":
        files = [p for p in Path(argv[2]).iterdir() if p.is_file() and p.name != Path(argv[3]).name]
        write_checksums(files, Path(argv[3]))
        problems = []
    elif len(argv) == 3 and argv[1] == "verify":
        problems = verify(Path(argv[2]))
    else:
        print(__doc__)
        return 2
    for problem in problems:
        print(f"FAIL {problem}")
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
