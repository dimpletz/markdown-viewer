#!/usr/bin/env python
"""Report static-analysis findings (fail on NEW ones) and gate shipped-JavaScript advisories.

Usage: ci_baseline_compare.py --base <checkout of the PR base> --head <checkout under test>

pylint, mypy and Bandit are compared with the base commit: only NEW findings fail, and the
pre-existing counts are printed so the result is not mistaken for a clean bill of health.

Advisories for the JavaScript that ships (Electron, vendored assets, DOMPurify embedded in
Mermaid) are NOT compared with the base: every advisory fails unless it is listed with a reason
in scripts/accepted_advisories.json, so an advisory that already exists in the base cannot slip
through merely because it is old. OSV errors fail the check (fail closed).
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Counter, Dict, List, Set, Tuple

Finding = Tuple[str, ...]
BANDIT_EXCLUDES = "markdown_viewer/electron,markdown_viewer/temp,markdown_viewer/uploads"
ELECTRON = Path("markdown_viewer/electron")
VENDOR = ELECTRON / "renderer" / "vendor"
ACCEPTED_FILE = Path(__file__).with_name("accepted_advisories.json")
MERMAID_EMBEDDED_DOMPURIFY = r"DOMPurify/blob/(\d+\.\d+\.\d+)"
VENDORED_ASSETS = {  # npm package -> (file, version regex)
    "dompurify": ("purify.min.js", r"@license DOMPurify (\d+\.\d+\.\d+)"),
    "axios": ("axios/axios.min.js", r"Axios v(\d+\.\d+\.\d+)"),
    "marked": ("marked/marked.min.js", r"marked v(\d+\.\d+\.\d+)"),
    "highlight.js": ("highlightjs/highlight.min.js", r"Highlight\.js v(\d+\.\d+\.\d+)"),
    "katex": ("katex/katex.min.js", r'version:\s*"(\d+\.\d+\.\d+)"'),
    "mermaid": ("mermaid/mermaid.min.js", r'\bversion:\s*"(1[12]\.\d+\.\d+)"'),
}


def run(command: list, cwd: Path) -> str:
    done = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return done.stdout


def normalise(message: str, message_id: str) -> str:
    """Line counts and snippets inside module-level messages change with unrelated edits."""
    return re.sub(r"\d+", "N", message) if message_id in ("C0302", "R0801") else message


def pylint(root: Path) -> Counter[Finding]:
    out = run(
        [sys.executable, "-m", "pylint", "markdown_viewer", "--output-format=json", "--score=n"],
        root,
    )
    items = json.loads(out or "[]")
    return collections.Counter(
        (i["path"].replace("\\", "/"), i["message-id"], normalise(i["message"], i["message-id"]))
        for i in items
        if i["message-id"] != "R0801"  # duplicate-code text embeds shifting snippets; counted below
    ) + collections.Counter(("duplicate-code",) * 3 for i in items if i["message-id"] == "R0801")


def mypy(root: Path) -> Counter[Finding]:
    keys = []
    for line in run([sys.executable, "-m", "mypy", "markdown_viewer"], root).splitlines():
        match = re.match(r"(.+?):\d+: error: (.*)", line)
        if match:
            keys.append((match.group(1).replace("\\", "/"), match.group(2)))
    return collections.Counter(keys)


def bandit(root: Path) -> Counter[Finding]:
    out = run(
        [
            sys.executable,
            "-m",
            "bandit",
            "-r",
            "markdown_viewer",
            "-f",
            "json",
            "-q",
            "--exclude",
            BANDIT_EXCLUDES,
        ],
        root,
    )
    results = json.loads(out[out.index("{") :])["results"]

    def first_code_line(code: str) -> str:  # identify by source text, since line numbers shift
        for line in code.splitlines():
            match = re.match(r"\d+\s+(.*)", line)
            if match and match.group(1).strip():
                return match.group(1).strip()[:60]
        return ""

    return collections.Counter(
        (
            r["filename"].replace("\\", "/").split("markdown_viewer/", 1)[-1],
            r["test_id"],
            first_code_line(r["code"]),
        )
        for r in results
    )


def vendored_versions(root: Path) -> Dict[str, str]:
    versions = {}
    for package, (relative, pattern) in VENDORED_ASSETS.items():
        path = root / VENDOR / relative
        if path.is_file():
            match = re.search(pattern, path.read_text(encoding="utf-8", errors="replace"))
            if match:
                versions[package] = match.group(1)
    return versions


def osv_advisories(package: str, version: str) -> set:
    body = json.dumps(
        {"version": version, "package": {"name": package, "ecosystem": "npm"}}
    ).encode()
    request = urllib.request.Request(
        "https://api.osv.dev/v1/query", data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310 - fixed https URL
        return {vuln["id"] for vuln in json.load(response).get("vulns", [])}


def shipped_components(root: Path) -> List[Tuple[str, str, str]]:
    """(label, npm package, exact version) for everything the desktop app ships."""
    components = [(name, name, ver) for name, ver in sorted(vendored_versions(root).items())]
    mermaid = root / VENDOR / "mermaid" / "mermaid.min.js"
    if mermaid.is_file():
        match = re.search(
            MERMAID_EMBEDDED_DOMPURIFY, mermaid.read_text(encoding="utf-8", errors="replace")
        )
        if match:
            components.append(("dompurify (embedded in mermaid)", "dompurify", match.group(1)))
    lock = root / ELECTRON / "package-lock.json"
    if lock.is_file():
        packages = json.loads(lock.read_text(encoding="utf-8"))["packages"]
        components.append(("electron", "electron", packages["node_modules/electron"]["version"]))
        nested = packages.get("node_modules/mermaid/node_modules/katex")
        if nested:  # the KaTeX copy that Mermaid's bundle is built with
            components.append(("katex (embedded in mermaid)", "katex", nested["version"]))
    return components


REQUIRED_ACCEPTANCE_FIELDS = (
    "affected",
    "patched",
    "source",
    "reviewed",
    "exposure",
    "mitigations",
    "reason",
)


def load_accepted() -> Dict[str, Set[str]]:
    """Reviewed advisory ids per component, from scripts/accepted_advisories.json."""
    accepted: Dict[str, Set[str]] = {}
    for entry in json.loads(ACCEPTED_FILE.read_text(encoding="utf-8"))["accepted"]:
        advisory = entry.get("id", "")
        if not re.fullmatch(r"GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}", advisory):
            raise ValueError(f"accepted advisory has an invalid identifier: {advisory!r}")
        missing = [f for f in REQUIRED_ACCEPTANCE_FIELDS if not str(entry.get(f, "")).strip()]
        if missing:
            raise ValueError(f"accepted advisory {advisory} has no recorded {', '.join(missing)}")
        if not entry["source"].endswith("/" + advisory):
            raise ValueError(f"accepted advisory {advisory} cites a source for another advisory")
        accepted.setdefault(entry["component"], set()).add(advisory)
    return accepted


def gate_shipped_advisories(root: Path, lookup, accepted: Dict[str, Set[str]]) -> bool:
    """Fail on any advisory that has not been explicitly reviewed and accepted."""
    ok = True
    for label, package, version in shipped_components(root):
        found = lookup(package, version)
        allowed = accepted.get(label, set())
        blocking = found - allowed
        print(
            f"   {label} {version}: {len(found)} advisories, "
            f"{len(found & allowed)} accepted, {len(blocking)} blocking"
        )
        if blocking:
            ok = False
            print(f"      BLOCKING {sorted(blocking)}")
        stale = allowed - found
        if stale:
            print(f"      note: accepted but no longer applicable (remove): {sorted(stale)}")
    return ok


def report_counter(name: str, base: Counter, head: Counter) -> bool:
    new, fixed = head - base, base - head
    print(f"== {name}: {sum(head.values())} in head, {sum(base.values())} pre-existing in base")
    for key, count in new.items():
        print(f"   NEW   x{count} {key}")
    for key, count in fixed.items():
        print(f"   fixed x{count} {key}")
    return not new


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--head", type=Path, default=Path("."))
    args = parser.parse_args()

    ok = True
    for name, tool in (("pylint", pylint), ("mypy", mypy), ("bandit", bandit)):
        ok &= report_counter(name, tool(args.base), tool(args.head))

    print("== shipped JavaScript (advisories from OSV, by exact version; base is NOT a baseline)")
    ok &= gate_shipped_advisories(args.head, osv_advisories, load_accepted())
    print(
        "RESULT:",
        (
            "no new static-analysis findings and no unaccepted advisories "
            "(pre-existing static-analysis findings above are NOT resolved)"
            if ok
            else "FAILED: new static-analysis findings or unaccepted advisories"
        ),
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
