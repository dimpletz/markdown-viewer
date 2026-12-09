"""Drift detection between the vendored renderer assets and their declarations.

The authoritative checks live in ``scripts/sync_renderer_vendor.py --check``; these tests run
them on every pytest run and add a minimum-secure-version floor per package.
"""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ELECTRON = ROOT / "markdown_viewer" / "electron"
VENDOR = ELECTRON / "renderer" / "vendor"

spec = importlib.util.spec_from_file_location(
    "sync_renderer_vendor", ROOT / "scripts" / "sync_renderer_vendor.py"
)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

# First releases without an applicable advisory (see docs/dependency-governance.md).
MINIMUM_SECURE = {
    "dompurify": (3, 5, 0),  # GHSA-hrxw-jjj6-2g2j
    "mermaid": (11, 16, 1),
    "axios": (1, 20, 0),
}
PACKAGES = ["axios", "dompurify", "highlight.js", "katex", "marked", "mermaid"]


def test_sync_check_reports_no_problems():
    assert sync.check() == []


def test_every_vendored_package_is_tracked_in_the_manifest():
    manifest = json.loads((VENDOR / "VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
    assert sorted(manifest["packages"]) == PACKAGES


def test_there_is_exactly_one_standalone_dompurify_copy():
    assert [p.name for p in VENDOR.rglob("purify*.js")] == ["purify.min.js"]


@pytest.mark.parametrize("package", sorted(MINIMUM_SECURE))
def test_vendored_version_is_not_older_than_the_minimum_secure_release(package):
    version = sync.parse_version(sync.vendored_version(package))
    assert version >= MINIMUM_SECURE[package]


@pytest.mark.parametrize("package", sorted(MINIMUM_SECURE))
def test_declared_range_floor_is_secure(package):
    declared = json.loads((ELECTRON / "package.json").read_text(encoding="utf-8"))["dependencies"]
    assert sync.parse_version(declared[package]) >= MINIMUM_SECURE[package]


def test_there_is_no_second_node_manifest_to_drift():
    assert not (ROOT / "package.json").exists()


def test_electron_lock_is_tracked_and_matches_the_manifest():
    lock = json.loads((ELECTRON / "package-lock.json").read_text(encoding="utf-8"))
    manifest = json.loads((ELECTRON / "package.json").read_text(encoding="utf-8"))
    root = lock["packages"][""]
    assert root["dependencies"] == manifest["dependencies"]
    assert root["devDependencies"] == manifest["devDependencies"]


def test_electron_runtime_is_a_supported_major():
    lock = json.loads((ELECTRON / "package-lock.json").read_text(encoding="utf-8"))
    major = int(lock["packages"]["node_modules/electron"]["version"].split(".")[0])
    assert major >= 43  # 28.x carries 45 published advisories (see docs/dependency-governance.md)


def test_embedded_dompurify_in_mermaid_is_reported():
    version = sync.embedded_dompurify_version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version or "")


def test_accepted_advisory_premises_still_hold_for_the_bundled_mermaid():
    """The Mermaid-embedded DOMPurify/KaTeX acceptances rely on options that are never enabled."""
    bundle = (VENDOR / "mermaid" / "mermaid.min.js").read_text(encoding="utf-8")
    for option in ("IN_PLACE", "SAFE_FOR_TEMPLATES", "PARSER_MEDIA_TYPE"):
        assert not re.search(option + r"\s*:", bundle), f"Mermaid now sets {option}"
    sanitize_configs = re.findall(r"\.sanitize\([^;]{0,10},(\{[^}]{0,200}\})", bundle)
    assert sanitize_configs
    for config in sanitize_configs:
        assert not re.search(r"IN_PLACE|SAFE_FOR_TEMPLATES|PARSER_MEDIA_TYPE", config)
    assert "renderToString(a,{throwOnError:!0,displayMode:!0,output:n})" in bundle  # no `trust`


def test_renderer_never_enables_katex_trust():
    scripts = "".join(
        p.read_text(encoding="utf-8") for p in (VENDOR.parent / "scripts").glob("*.js")
    )
    assert "renderMathInElement" in scripts
    assert not re.search(r"\btrust\s*:", scripts)


def test_hashes_of_text_assets_ignore_line_endings_but_binaries_do_not(tmp_path):
    """A checkout on any platform (LF) must hash like the npm copy (may contain CRLF)."""
    crlf, lf = tmp_path / "a.min.js", tmp_path / "b.min.js"
    crlf.write_bytes(b"/*! v1 */\r\nvar a=1;\r\n")
    lf.write_bytes(b"/*! v1 */\nvar a=1;\n")
    assert sync.sha256_of(crlf) == sync.sha256_of(lf)
    font_a, font_b = tmp_path / "a.woff2", tmp_path / "b.woff2"
    font_a.write_bytes(b"\x00\r\n\x01")
    font_b.write_bytes(b"\x00\n\x01")
    assert sync.sha256_of(font_a) != sync.sha256_of(font_b)


def test_manifest_hashes_match_a_pure_lf_checkout():
    """The vendored text files themselves must not rely on CRLF (.gitattributes enforces LF)."""
    for entry in json.loads((VENDOR / "VENDOR_MANIFEST.json").read_text(encoding="utf-8"))[
        "packages"
    ].values():
        for relative, expected in entry["files"].items():
            path = VENDOR / relative
            if path.suffix in sync.TEXT_SUFFIXES:
                lf = path.read_bytes().replace(b"\r\n", b"\n")
                assert hashlib.sha256(lf).hexdigest() == expected, relative
