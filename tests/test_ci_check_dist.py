"""The release-artefact checker must accept good artefacts and reject bad ones."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "ci_check_dist", ROOT / "scripts" / "ci_check_dist.py"
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

VERSION = check.project()["version"]
GOOD_METADATA = (
    f"Metadata-Version: 2.3\nName: markdown-viewer-app\nVersion: {VERSION}\nLicense: MIT\n"
    "Author: Ofelia B Webb\nRequires-Python: >=3.11.5,<3.15\nRequires-Dist: flask (>=3.1.3)\n"
)


def good_members():
    package = f'{{"version": "{VERSION}"}}'.encode()
    return {
        "markdown_viewer/__init__.py": f'__version__ = "{VERSION}"\n'.encode(),
        "markdown_viewer/desktop_auth.py": b"",
        "markdown_viewer/electron/main.js": b"",
        "markdown_viewer/electron/preload.js": b"",
        "markdown_viewer/electron/package.json": package,
        "markdown_viewer/electron/package-lock.json": package,
        "markdown_viewer/electron/renderer/vendor/VENDOR_MANIFEST.json": b"{}",
    }


def test_clean_members_and_metadata_pass():
    assert check.check_members("wheel", good_members(), VERSION) == []
    assert check.check_metadata("wheel", GOOD_METADATA, VERSION) == []


@pytest.mark.parametrize(
    "extra",
    [
        "markdown_viewer/electron/node_modules/x/index.js",
        "markdown_viewer/electron/renderer/vendor/mermaid.min.js.map",
        "launch_check.py",
        "tmp/dbg_net.py",
        "scripts/electron_e2e.py",
        ".env",
        "package.json",
    ],
)
def test_unexpected_files_are_rejected(extra):
    members = good_members() | {extra: b""}
    assert check.check_members("wheel", members, VERSION)


def test_known_preexisting_helper_is_explicitly_allowed():
    members = good_members() | {"markdown_viewer/electron/check_cov.py": b""}
    assert check.check_members("wheel", members, VERSION) == []


def test_secret_like_content_is_rejected():
    members = good_members() | {"markdown_viewer/x.py": b"token = 'ghp_" + b"a" * 36 + b"'"}
    assert any("secret-like" in p for p in check.check_members("wheel", members, VERSION))


def test_version_drift_in_the_desktop_package_is_rejected():
    members = good_members() | {"markdown_viewer/electron/package.json": b'{"version": "1.3.0"}'}
    assert any(
        "package.json is not version" in p for p in check.check_members("wheel", members, VERSION)
    )


def test_missing_required_file_is_rejected():
    members = good_members()
    del members["markdown_viewer/desktop_auth.py"]
    assert any("missing" in p for p in check.check_members("wheel", members, VERSION))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Author: Ofelia B Webb", "Author: Someone Else"),
        ("Requires-Python: >=3.11.5,<3.15", "Requires-Python: >=3.9"),
        (f"Version: {VERSION}", "Version: 1.3.7"),
        ("Requires-Dist: flask (>=3.1.3)", "Requires-Dist: pillow (>=10)"),
        ("License: MIT", "License: MIT\nMaintainer: Someone Else"),
        ("Author: Ofelia B Webb", "Author: Ofelia B Webb\nSummary: Co-authored-by: a bot"),
    ],
)
def test_bad_metadata_is_rejected(old, new):
    assert check.check_metadata("wheel", GOOD_METADATA.replace(old, new), VERSION)


def test_checksums_round_trip_and_detect_tampering(tmp_path):
    (tmp_path / "a.whl").write_bytes(b"one")
    (tmp_path / "b.tar.gz").write_bytes(b"two")
    sums = tmp_path / "SHA256SUMS.txt"
    assert check.main(["x", "checksums", str(tmp_path), str(sums)]) == 0
    assert "a.whl" in sums.read_text() and "SHA256SUMS" not in sums.read_text()
    assert check.verify(sums) == []
    (tmp_path / "a.whl").write_bytes(b"tampered")
    assert check.verify(sums) == ["checksum mismatch for a.whl"]
    (tmp_path / "b.tar.gz").unlink()
    assert "missing b.tar.gz" in check.verify(sums)


def test_inspect_requires_exactly_one_wheel_and_one_sdist(tmp_path):
    assert check.inspect(tmp_path)
