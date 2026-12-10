# Continuous Integration

Three GitHub Actions workflows live in `.github/workflows/`. None of them publishes, deploys or
creates a release, and none uses secrets. Every third-party action is pinned to a full commit SHA
(the release tag is kept in a comment).

| Workflow | Trigger | What it runs |
|----------|---------|--------------|
| `ci.yml` | pull requests to `main`, manual | 4 test jobs (below) + one desktop (Electron) job + one quality/security job |
| `compat-matrix.yml` | manual, or the `full-matrix` label on a pull request | the full matrix: Windows, Linux and macOS x Python 3.11-3.14 (12 jobs) |
| `release-artifacts.yml` | pull requests to `main`, manual | builds the wheel, sdist and Windows installer on clean runners and validates them (see "Release artefacts") |
| `publish.yml` | manual only | publishes the already validated wheel and sdist to PyPI (see "Publishing to PyPI") |
| `validate.yml` | called by the first two | one platform/Python combination (see steps below) |

## Pull request matrix

| OS | Python |
|----|--------|
| Windows | 3.11 (oldest supported) |
| Windows | 3.14 |
| Linux | 3.14 |
| macOS | 3.14 |

## What each test job does

1. `pip install .` (as users install it) and `pip check`.
2. Installs the Playwright Chromium browser.
3. Console encoding, log encoding and security regression suites, each as its own visible step.
4. The full test suite with line and branch coverage (term report, step summary, `coverage.xml` artifact).
5. `scripts/ci_cli_smoke.py`: runs the **installed** `mdview` from a temporary directory (it fails if
   the repository checkout would be imported instead) under UTF-8, CP1252 and ASCII output,
   redirected output, Unicode file names and Markdown content, and success/failure exit codes.
6. Windows only: the smoke test again under console code pages 437, 850 and 1252.

The quality job checks Black and flake8, audits the resolved runtime dependencies with `pip-audit`
and runs `scripts/ci_baseline_compare.py`.

## Desktop job (Windows, one run per pull request)

`ci.yml` job `desktop` covers what the Python matrix cannot:

1. `npm ci` in `markdown_viewer/electron` (the tracked `package-lock.json` is authoritative), then
   `npm audit signatures` (registry signatures and provenance) and `node node_modules/electron/install.js`
   (Electron 45 no longer downloads its binary at install time; the download is checksum-verified).
2. `python scripts/sync_renderer_vendor.py --check`: `package.json`, the lock file, the vendored
   assets and their SHA-256 hashes in `VENDOR_MANIFEST.json` must agree.
3. `scripts/ci_electron_smoke.py`: launches the real Electron app (real, sandboxed window options)
   plus the Flask backend and drives the renderer over the DevTools protocol, in three scenarios:
   *authenticated* (shared per-launch desktop token: backend-rendered Mermaid, sub/superscript,
   marks, keys, KaTeX, highlighting, Unicode, PDF and Word export, environment-variable isolation,
   navigation/window-open restrictions, CSP without eval, IPC path restrictions, clean exit),
   *missing-token* and *wrong-token* (the backend refuses, and the user must see the banner and the
   status message instead of a silently limited preview).
4. `electron-builder --dir` into a temporary folder, then the same smoke test against the PACKAGED
   `Markdown Viewer.exe` (`--packaged`). Nothing is signed, uploaded or published.

Only Windows is covered. A Linux job would need `kernel.apparmor_restrict_unprivileged_userns=0`
(or `--no-sandbox`, which would disable the very sandbox the smoke test exists to exercise), and
macOS has not been exercised at all.

## Release artefacts

`release-artifacts.yml` never publishes, signs or releases anything; it only uploads short-lived
workflow artefacts (14 days). Everything is built on GitHub-hosted runners from the checked-out commit.

1. **Build** (Linux): `python -m build` produces one wheel and one sdist; `twine check --strict`
   validates the descriptions; `scripts/ci_check_dist.py inspect` verifies, in both archives, the
   release version (package, Electron package and lock), the author, `Requires-Python`, the absence of
   Pillow/urllib3, of `node_modules`, source maps, temporary or debugging scripts, key/secret-like
   files and content, and of a root `package.json`. `markdown_viewer/electron/check_cov.py` is a
   known pre-existing helper that is explicitly allow-listed.
2. **Install and smoke test** (Linux 3.11 and 3.14, Windows 3.11 and 3.14, macOS 3.14): checksums are
   verified, the wheel is installed, the interpreter minimum (3.11.5) is asserted, `mdview --version`
   must equal the release version when run outside the checkout, the installed-CLI smoke tests run,
   then the sdist is installed in its place.
3. **Windows installer**: `npm ci`, `npm audit signatures` (retried; on a persistent registry key-lookup
   failure the artefact job reports a warning, because `npm ci` has already verified every tarball
   against the lock integrity hashes and the CI desktop job enforces the signature check on the same
   lock), vendored-asset check, production
   `npm audit` (no moderate or worse) and an audit that fails only on critical findings and reports
   the rest, then an unsigned NSIS installer is built. The packaged `app.asar` must not contain `tar`,
   electron-builder or temporary scripts and must carry the release version and author. The installer
   is installed silently, the installed app is exercised by `scripts/ci_electron_smoke.py --packaged`
   against the wheel's backend, then uninstalled.
4. **Checksums**: a combined `SHA256SUMS.txt` (wheel, sdist, installer) is regenerated, re-verified and
   uploaded as `release-bundle`.

Only Windows desktop distribution is built and tested; Linux and macOS desktop builds are not.

## Publishing to PyPI

`publish.yml` uses PyPI Trusted Publishing (OIDC): there is no PyPI token or secret. It only runs
when started manually from `main` and never builds anything.

One-time setup:

1. **PyPI** (project `markdown-viewer-app`): *Manage > Publishing > Add a new publisher > GitHub*
   (for a project that does not exist yet use *Account settings > Publishing > Add a new pending
   publisher*) with owner `dimpletz`, repository `markdown-viewer`, workflow `publish.yml` and
   environment `pypi`.
2. **GitHub** (*Settings > Environments > New environment*): create `pypi`; enable *Required
   reviewers* and add yourself; set *Deployment branches and tags* to `main` only. Do not add secrets.

Releasing, after the release PR is merged and the tag `vX.Y.Z` points at the merge commit on `main`:

1. Run **Release artefacts** manually on the tag (*Run workflow > Use workflow from: tag vX.Y.Z*) and
   wait for it to succeed. Note its run ID (the number in the run URL).
2. Run **Publish to PyPI** from `main` with the tag, the run ID and the tag again as confirmation.
3. The `verify` job checks that the run succeeded for exactly the tagged commit, that the tag is on
   `main`, that `pyproject.toml` carries the tag's version, the SHA-256 checksums, the wheel and sdist
   contents, and that the version is not already on PyPI. The `publish` job then waits for the
   `pypi` environment reviewer, re-verifies the checksums and uploads the two files.

Publishing the same version twice fails (the version check, `skip-existing: false`, and PyPI itself).
Artefacts expire after 14 days; after that, run **Release artefacts** on the tag again.

## Existing findings are not hidden

pylint, mypy and Bandit report findings that existed before this CI was added. The baseline script
runs each tool on the pull request base commit and on the head commit and fails **only when the head
has findings the base does not**. The pre-existing counts are printed on every run so the result is
never mistaken for "clean".

Advisories for shipped JavaScript are **not** compared with the base. Electron (from the lock
file), every vendored asset and the DOMPurify copy bundled inside Mermaid are looked up in OSV by
exact version, and any advisory fails the job unless it is listed, with a reason and review date, in
`scripts/accepted_advisories.json`. An old advisory therefore cannot pass just because the base
commit already had it. OSV being unreachable also fails the job (fail closed).

## Limits

- Windows console code pages (`chcp`) only change an attached console; GitHub-hosted steps pipe
  their output, so these steps confirm redirected-output behaviour under each code page, not an
  interactive console window.
- The workflows have been checked with `actionlint` and the commands they run were executed
  locally, but they have not run on GitHub yet; macOS in particular is unverified.
- The npm lock file is used for Electron and the dependency tree; the shipped renderer files are
  the vendored copies, which is why both are checked.

## Estimated cost and duration (estimates, not measurements)

| Run | Jobs | Typical wall time | Billed minutes (approx.) |
|-----|------|-------------------|--------------------------|
| Pull request | 6 | 8-15 min (jobs run in parallel) | about 45 (Windows x3, macOS x1 billed at higher multipliers) |
| Full matrix | 12 | 12-20 min | about 80-100 |

Local Linux runs of the whole suite took 1-2 minutes per Python version; installing Chromium, a
cold pip cache and slower Windows runners account for the rest.
