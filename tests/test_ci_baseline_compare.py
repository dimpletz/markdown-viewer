"""The advisory gate must not accept an advisory merely because the base commit already had it."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "ci_baseline_compare", ROOT / "scripts" / "ci_baseline_compare.py"
)
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


def test_shipped_components_include_electron_embedded_dompurify_and_every_asset():
    labels = {label for label, _, _ in compare.shipped_components(ROOT)}
    assert labels == {
        "axios",
        "dompurify",
        "highlight.js",
        "katex",
        "marked",
        "mermaid",
        "dompurify (embedded in mermaid)",
        "katex (embedded in mermaid)",
        "electron",
    }


def test_unaccepted_advisory_fails_the_gate(capsys):
    def lookup(package, _version):
        return {"GHSA-new-0001"} if package == "electron" else set()

    assert compare.gate_shipped_advisories(ROOT, lookup, {}) is False
    assert "BLOCKING ['GHSA-new-0001']" in capsys.readouterr().out


def test_accepted_advisory_passes_only_for_its_own_component():
    def lookup(package, _version):
        return {"GHSA-238p-pmpm-9mq7"} if package == "katex" else set()

    accepted = compare.load_accepted()
    assert compare.gate_shipped_advisories(ROOT, lookup, accepted) is True
    assert (
        compare.gate_shipped_advisories(ROOT, lambda *_: {"GHSA-238p-pmpm-9mq7"}, accepted) is False
    )


def test_every_accepted_advisory_is_fully_documented():
    entries = json.loads(compare.ACCEPTED_FILE.read_text(encoding="utf-8"))["accepted"]
    assert entries
    for entry in entries:
        for field in compare.REQUIRED_ACCEPTANCE_FIELDS:
            assert str(entry[field]).strip(), f"{entry['id']} lacks {field}"
        assert entry["source"] == f"https://github.com/advisories/{entry['id']}"
    assert compare.load_accepted()  # also validates identifiers and sources


def test_every_accepted_advisory_still_applies_to_a_shipped_component():
    labels = {label for label, _, _ in compare.shipped_components(ROOT)}
    for entry in json.loads(compare.ACCEPTED_FILE.read_text(encoding="utf-8"))["accepted"]:
        assert entry["component"] in labels, f"{entry['id']}: unknown component"


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"component": "x", "id": "GHSA-x", "reason": "r"}, "invalid identifier"),
        ({"component": "x", "id": "GHSA-aaaa-bbbb-cccc", "reason": ""}, "no recorded"),
        (
            {
                "component": "x",
                "id": "GHSA-aaaa-bbbb-cccc",
                "affected": "<1",
                "patched": "1",
                "source": "https://github.com/advisories/GHSA-dddd-eeee-ffff",
                "reviewed": "2026-12-09",
                "exposure": "e",
                "mitigations": "m",
                "reason": "r",
            },
            "source for another advisory",
        ),
    ],
)
def test_incomplete_or_inconsistent_acceptances_are_rejected(tmp_path, monkeypatch, entry, message):
    bad = tmp_path / "accepted.json"
    bad.write_text(json.dumps({"accepted": [entry]}))
    monkeypatch.setattr(compare, "ACCEPTED_FILE", bad)
    with pytest.raises(ValueError, match=message):
        compare.load_accepted()
