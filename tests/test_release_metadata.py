"""Release metadata: every project-owned version and Python-floor declaration must agree."""

import json
import re
import tomllib
from pathlib import Path

import markdown_viewer

ROOT = Path(__file__).resolve().parents[1]
ELECTRON = ROOT / "markdown_viewer" / "electron"
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["poetry"]
MINIMUM_PYTHON = "3.11.5"


def test_python_and_electron_versions_agree():
    version = PYPROJECT["version"]
    assert markdown_viewer.__version__ == version
    assert json.loads((ELECTRON / "package.json").read_text(encoding="utf-8"))["version"] == version
    lock = json.loads((ELECTRON / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["version"] == version
    assert lock["packages"][""]["version"] == version


def test_version_is_a_plain_release_version():
    assert re.fullmatch(r"\d+\.\d+\.\d+", PYPROJECT["version"])


def test_desktop_about_dialog_reads_the_packaged_version():
    main = (ELECTRON / "main.js").read_text(encoding="utf-8")
    assert "app.getVersion()" in main
    assert not re.search(r"Markdown Viewer v\d", main)


def test_python_floor_is_declared_consistently():
    assert PYPROJECT["dependencies"]["python"] == f">={MINIMUM_PYTHON},<3.15"
    classifiers = [c for c in PYPROJECT["classifiers"] if "Python ::" in c and c[-1].isdigit()]
    assert {c.rsplit(" ", 1)[1] for c in classifiers} >= {"3.11", "3.12", "3.13", "3.14"}
    assert not any(c.endswith((" 3.9", " 3.10")) for c in classifiers)
    lock = (ROOT / "poetry.lock").read_text(encoding="utf-8")
    assert f'python-versions = ">={MINIMUM_PYTHON},<3.15"' in lock
    setup = (ROOT / "markdown_viewer" / "setup.py").read_text(encoding="utf-8")
    assert "(3, 11, 5)" in setup and f"Python {MINIMUM_PYTHON} or higher" in setup


def test_author_metadata_names_the_sole_author():
    assert PYPROJECT["authors"] == ["Ofelia B Webb <ofelia.b.webb@gmail.com>"]
    assert markdown_viewer.__author__ == "Ofelia B Webb"
    package = json.loads((ELECTRON / "package.json").read_text(encoding="utf-8"))
    assert package["author"] == "Ofelia B Webb"
    assert PYPROJECT["license"] == "MIT"


def test_resolved_soupsieve_is_a_patched_release():
    lock = (ROOT / "poetry.lock").read_text(encoding="utf-8")
    version = re.search(r'name = "soupsieve"\nversion = "([\d.]+)"', lock).group(1)
    assert tuple(int(p) for p in version.split(".")) >= (4, 0)
