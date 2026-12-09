#!/usr/bin/env python
"""Synchronize and verify the Electron renderer's vendored JavaScript/CSS assets.

Source of truth (see docs/dependency-governance.md):

* ``markdown_viewer/electron/package.json``      declared ranges (the only Node manifest)
* ``markdown_viewer/electron/package-lock.json`` exact resolved versions (tracked, ``npm ci``)
* ``markdown_viewer/electron/renderer/vendor/``  the files that actually ship
* ``vendor/VENDOR_MANIFEST.json``                version + SHA-256 of every shipped asset

Modes:

``python scripts/sync_renderer_vendor.py``                  copy every asset from node_modules
``python scripts/sync_renderer_vendor.py --only mermaid``   copy only the named package(s)
``python scripts/sync_renderer_vendor.py --adopt marked``   record already-vendored files in the
                                                            manifest without copying (one-off bootstrap)
``python scripts/sync_renderer_vendor.py --check``          verify only; never modifies a file

Copying strips ``sourceMappingURL`` lines (blocked ``.map`` requests under the strict CSP).
Third-party licence headers inside the minified files are left untouched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ELECTRON_DIR = PROJECT_ROOT / "markdown_viewer" / "electron"
NODE_MODULES_DIR = ELECTRON_DIR / "node_modules"
VENDOR_DIR = ELECTRON_DIR / "renderer" / "vendor"
MANIFEST_PATH = VENDOR_DIR / "VENDOR_MANIFEST.json"
INDEX_HTML = ELECTRON_DIR / "renderer" / "index.html"
ELECTRON_PACKAGE = ELECTRON_DIR / "package.json"
ELECTRON_LOCK = ELECTRON_DIR / "package-lock.json"
ROOT_PACKAGE = PROJECT_ROOT / "package.json"

# package -> {path inside node_modules: path inside vendor/}
PACKAGE_ASSETS: Dict[str, Dict[str, str]] = {
    "marked": {"marked/marked.min.js": "marked/marked.min.js"},
    "mermaid": {"mermaid/dist/mermaid.min.js": "mermaid/mermaid.min.js"},
    "katex": {
        "katex/dist/katex.min.js": "katex/katex.min.js",
        "katex/dist/contrib/auto-render.min.js": "katex/auto-render.min.js",
        "katex/dist/katex.min.css": "katex/katex.min.css",
    },
    "highlight.js": {
        "highlight.js/lib/common.min.js": "highlightjs/highlight.min.js",
        "highlight.js/styles/monokai.min.css": "highlightjs/monokai.min.css",
    },
    "axios": {"axios/dist/axios.min.js": "axios/axios.min.js"},
    "dompurify": {"dompurify/dist/purify.min.js": "purify.min.js"},
}
ASSET_MAP = {src: dst for assets in PACKAGE_ASSETS.values() for src, dst in assets.items()}

# File (inside vendor/) whose header/body carries the library's own version string.
VERSION_SOURCES: Dict[str, Tuple[str, str]] = {
    "marked": ("marked/marked.min.js", r"marked v(\d+\.\d+\.\d+)"),
    "mermaid": ("mermaid/mermaid.min.js", r'\bversion:\s*"(1[12]\.\d+\.\d+)"'),
    "katex": ("katex/katex.min.js", r'\bversion:\s*"(0\.\d+\.\d+)"'),
    "highlight.js": ("highlightjs/highlight.min.js", r"Highlight\.js v(\d+\.\d+\.\d+)"),
    "axios": ("axios/axios.min.js", r"Axios v(\d+\.\d+\.\d+)"),
    "dompurify": ("purify.min.js", r"@license DOMPurify (\d+\.\d+\.\d+)"),
}
EMBEDDED_DOMPURIFY = ("mermaid/mermaid.min.js", r"DOMPurify/blob/(\d+\.\d+\.\d+)")
SOURCE_MAP_LINE = re.compile(r"^.*sourceMappingURL.*$", re.MULTILINE)
KATEX_FONT_URL = re.compile(r"url\((?:\"|')?(fonts/[^)\"']+)(?:\"|')?\)")
CDN_URL = re.compile(
    r"https?://(?:cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|unpkg\.com"
    r"|ajax\.googleapis\.com|stackpath\.bootstrapcdn\.com)",
    re.IGNORECASE,
)

Version = Tuple[int, int, int]


def parse_version(text: str) -> Version:
    """Return (major, minor, patch) from the first x.y.z found in *text*."""
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        raise ValueError(f"no x.y.z version in {text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def satisfies(version: Version, declared: str) -> bool:
    """Minimal npm range check for the exact, ``^`` and ``~`` forms this project uses."""
    declared = declared.strip()
    floor = parse_version(declared)
    if declared.startswith("^"):
        upper = (floor[0] + 1, 0, 0) if floor[0] else (0, floor[1] + 1, 0)
        return floor <= version < upper
    if declared.startswith("~"):
        return floor <= version < (floor[0], floor[1] + 1, 0)
    if declared[0].isdigit():
        return version == floor
    raise ValueError(f"unsupported range style {declared!r}")


TEXT_SUFFIXES = (".js", ".css", ".json")


def sha256_of(path: Path) -> str:
    """SHA-256 of a file; text files are hashed with LF line endings.

    ``.gitattributes`` forces LF for text files in the repository, so a checkout on any platform
    (or a copy from npm, whose files may contain CRLF) must hash the same. Binary assets
    (fonts) are hashed byte for byte.
    """
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _search_vendored(relative: str, pattern: str, vendor_dir: Path) -> Optional[str]:
    path = vendor_dir / relative
    if not path.is_file():
        return None
    match = re.search(pattern, path.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else None


def vendored_version(package: str, vendor_dir: Path = VENDOR_DIR) -> Optional[str]:
    """Version string found inside the vendored file, or None if missing/unrecognised."""
    return _search_vendored(*VERSION_SOURCES[package], vendor_dir)


def embedded_dompurify_version(vendor_dir: Path = VENDOR_DIR) -> Optional[str]:
    """Version of the DOMPurify copy bundled inside mermaid.min.js."""
    return _search_vendored(*EMBEDDED_DOMPURIFY, vendor_dir)


def load_json(path: Path) -> dict:
    """Read a JSON file as UTF-8."""
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest() -> dict:
    """Read the vendor manifest (empty structure when absent)."""
    return load_json(MANIFEST_PATH) if MANIFEST_PATH.is_file() else {"packages": {}}


def record_in_manifest(packages: Sequence[str]) -> None:
    """Record the current vendored version and file hashes of *packages*."""
    manifest = load_manifest()
    for package in packages:
        files = {dst: sha256_of(VENDOR_DIR / dst) for dst in PACKAGE_ASSETS[package].values()}
        manifest["packages"][package] = {"version": vendored_version(package), "files": files}
    manifest["packages"] = dict(sorted(manifest["packages"].items()))
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def copy_asset(src_rel: str, dst_rel: str) -> None:
    """Copy one asset from node_modules to renderer/vendor."""
    source_path = NODE_MODULES_DIR / src_rel
    dest_path = VENDOR_DIR / dst_rel
    if not source_path.exists():
        raise FileNotFoundError(f"Missing source asset: {source_path}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_path, dest_path)
    print(f"Synced {src_rel} -> {dest_path.relative_to(PROJECT_ROOT)}")


def sync_katex_fonts() -> None:
    """Copy KaTeX font files referenced by the vendored katex.min.css."""
    css_text = (VENDOR_DIR / "katex" / "katex.min.css").read_text(encoding="utf-8")
    for font_rel in sorted(set(KATEX_FONT_URL.findall(css_text))):
        source_path = NODE_MODULES_DIR / "katex" / "dist" / font_rel
        if not source_path.exists():
            raise FileNotFoundError(f"Missing KaTeX font asset: {source_path}")
        dest_path = VENDOR_DIR / "katex" / font_rel
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, dest_path)
    print("Synced KaTeX font files")


def strip_source_map_markers(paths: Sequence[Path]) -> None:
    """Remove sourceMappingURL lines from the given vendored JS/CSS files."""
    for path in paths:
        if path.suffix not in {".js", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        cleaned = SOURCE_MAP_LINE.sub("", text).rstrip() + "\n"
        if cleaned != text:
            path.write_text(cleaned, encoding="utf-8")


def assert_no_cdn_in_index() -> None:
    """Fail loudly if index.html still references an external CDN."""
    matches = CDN_URL.findall(INDEX_HTML.read_text(encoding="utf-8"))
    if matches:
        raise RuntimeError(
            f"index.html still contains CDN URL(s) after sync: {matches}\n"
            "Update the file to use local vendor/ paths."
        )


def check_manifests(problems: List[str]) -> Dict[str, str]:
    """Return the declared ranges of the only Node manifest (markdown_viewer/electron/package.json)."""
    if ROOT_PACKAGE.exists():
        problems.append(
            "a root package.json exists; markdown_viewer/electron/package.json is the only "
            "Node manifest and the root copy had no working build (it would drift)"
        )
    electron = load_json(ELECTRON_PACKAGE)
    return {**electron.get("dependencies", {}), **electron.get("devDependencies", {})}


def check_lock(declared: Dict[str, str], problems: List[str]) -> Dict[str, str]:
    """Check the tracked lock file against the declarations; return locked versions."""
    if not ELECTRON_LOCK.is_file():
        problems.append("markdown_viewer/electron/package-lock.json is missing (run `npm install`)")
        return {}
    lock = load_json(ELECTRON_LOCK)["packages"]
    root_entry = {**lock[""].get("dependencies", {}), **lock[""].get("devDependencies", {})}
    if root_entry != declared:
        problems.append(
            "package-lock.json was generated from different ranges than package.json: "
            f"{sorted(set(root_entry.items()) ^ set(declared.items()))} (run `npm install`)"
        )
    locked = {}
    for name, declared_range in declared.items():
        entry = lock.get(f"node_modules/{name}")
        if not entry:
            problems.append(f"{name} is declared but absent from package-lock.json")
            continue
        locked[name] = entry["version"]
        if not satisfies(parse_version(entry["version"]), declared_range):
            problems.append(
                f"locked {name} {entry['version']} violates declared range {declared_range}"
            )
    return locked


def check_vendored(locked: Dict[str, str], problems: List[str]) -> None:
    """Check shipped assets against the lock file and the manifest."""
    manifest = load_manifest()["packages"]
    for package, assets in PACKAGE_ASSETS.items():
        fix = f"run `python scripts/sync_renderer_vendor.py --only {package}` after `npm ci`"
        shipped = vendored_version(package)
        if shipped is None:
            problems.append(f"{package}: version not found in vendor/{VERSION_SOURCES[package][0]}")
        elif package in locked and shipped != locked[package]:
            problems.append(f"{package}: vendored {shipped} != locked {locked[package]} ({fix})")
        entry = manifest.get(package)
        if not entry:
            problems.append(f"{package}: not recorded in VENDOR_MANIFEST.json")
            continue
        if entry["version"] != shipped:
            problems.append(f"{package}: manifest {entry['version']} != vendored {shipped} ({fix})")
        for dst in assets.values():
            path = VENDOR_DIR / dst
            if not path.is_file():
                problems.append(f"{package}: expected asset vendor/{dst} is missing ({fix})")
            elif entry["files"].get(dst) != sha256_of(path):
                problems.append(f"{package}: vendor/{dst} differs from the manifest hash ({fix})")


def check() -> List[str]:
    """Non-mutating consistency check. Returns a list of actionable problems."""
    problems: List[str] = []
    declared = check_manifests(problems)
    locked = check_lock(declared, problems)
    check_vendored(locked, problems)
    return problems


def sync(packages: Sequence[str]) -> None:
    """Copy the assets of *packages* from node_modules and refresh their manifest entries."""
    copied = []
    for package in packages:
        for src, dst in PACKAGE_ASSETS[package].items():
            copy_asset(src, dst)
            copied.append(VENDOR_DIR / dst)
    if "katex" in packages:
        sync_katex_fonts()
    strip_source_map_markers(copied)
    assert_no_cdn_in_index()
    record_in_manifest(packages)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the requested mode."""
    parser = argparse.ArgumentParser(description="Synchronize/verify vendored renderer assets.")
    parser.add_argument("--check", action="store_true", help="verify only; modify nothing")
    parser.add_argument("--only", nargs="+", choices=sorted(PACKAGE_ASSETS), metavar="PACKAGE")
    parser.add_argument("--adopt", nargs="+", choices=sorted(PACKAGE_ASSETS), metavar="PACKAGE")
    args = parser.parse_args(argv)

    if args.check:
        problems = check()
        for problem in problems:
            print(f"DRIFT: {problem}", file=sys.stderr)
        print(
            "Vendor assets are consistent" if not problems else f"{len(problems)} problem(s) found"
        )
        return 1 if problems else 0
    if args.adopt:
        record_in_manifest(args.adopt)
        print(f"Recorded {', '.join(args.adopt)} in {MANIFEST_PATH.relative_to(PROJECT_ROOT)}")
        return 0
    if not NODE_MODULES_DIR.exists():
        print(
            "node_modules is missing. Run `npm ci` in markdown_viewer/electron first.",
            file=sys.stderr,
        )
        return 1
    try:
        sync(args.only or list(PACKAGE_ASSETS))
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Vendor sync failed: {exc}", file=sys.stderr)
        return 1
    print("Renderer vendor sync complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
