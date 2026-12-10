## Purpose

Markdown Viewer is a cross-platform desktop + CLI markdown rendering app. **Backend**: Flask 3.1 (Python 3.11.5–3.14) exposing a 12-endpoint REST API for rendering, file I/O, PDF/Word export (playwright + python-docx), and translation. **Frontend**: Electron + vanilla ES6 (Marked.js, Mermaid, KaTeX, highlight.js, DOMPurify). Stateless — no database; SQLite-style favourites repo lives under `markdown_viewer/db/`. Run locally with `mdview` (CLI) or `python -m markdown_viewer` (server). Test with `pytest`. Format with `black .`. Lint with `flake8` / `pylint`.

## Tree

- markdown_viewer/ — Python package (Flask app, CLI, routes, server)
- markdown_viewer/app.py — Flask factory, CORS, CSRF, security headers
- markdown_viewer/routes.py — main API blueprint (12 endpoints)
- markdown_viewer/favourites_routes.py — favourites API
- markdown_viewer/cli.py — `mdview` CLI entry point
- markdown_viewer/server.py — threaded server + PID management
- markdown_viewer/desktop_auth.py — per-launch desktop token (`--desktop`); a valid token replaces CSRF for that request only, CSRF is unchanged otherwise
- markdown_viewer/db/ — SQLite favourites repo
- markdown_viewer/exporters/ — PDF (playwright) + Word (python-docx) exporters
- markdown_viewer/processors/ — markdown processor
- markdown_viewer/translators/ — content translator
- markdown_viewer/utils/ — file_handler + helpers
- markdown_viewer/utils/console.py — `safe_print`: encoding-safe stdout/stderr output (ASCII fallbacks); use instead of `print` for any text that may contain Unicode
- markdown_viewer/electron/ — Electron shell (main.js, preload.js, renderer/)
- markdown_viewer/electron/renderer/vendor/ — vendored frontend assets (marked, mermaid, katex, highlight.js, axios, DOMPurify)
- tests/ — pytest suite (unit + integration + regression); mirrors package layout
- README.md — user documentation with installation guide and troubleshooting section
- tests/integration/, tests/regression/ — end-to-end workflows; permanent bug-guard tests (incl. `test_console_encoding.py`: CLI under CP1252/ASCII)
- tests/test_renderer_vendor.py, test_vendor_consistency.py — vendor-only assets, no source maps; `sync_renderer_vendor.py check()`, min secure versions, manifests/lock agree
- tests/test_console.py, test_console_output_paths.py, test_log_encoding.py — `safe_print`, strict-stream CLI/setup output, UTF-8 log handler + legacy-log archival (`logs/markdown_viewer.utf8.log`)
- tests/test_dompurify_security.py, test_mermaid_axios_security.py — vendored DOMPurify/Mermaid/Axios in real Chromium with the app's real configs
- tests/test_electron_preload.py, test_electron_main.py, test_desktop_auth.py, test_electron_app.py — preload/main under node with a stub `electron` (sandbox `require`, token, navigation, IPC sender checks); token vs CSRF; the real app via `scripts/ci_electron_smoke.py` (skipped without the binary)
- tests/test_ci_baseline_compare.py, test_dependency_security.py — advisory gate fails on unaccepted advisories; pymdown ReDoS / Werkzeug device-name regressions
- .github/workflows/ — `ci.yml` (PR + Electron desktop job), `compat-matrix.yml` (manual, 12 combos), `release-artifacts.yml` (wheel/sdist/Windows installer build + validation, checksums), `publish.yml` (manual, approval-gated PyPI Trusted Publishing of the validated wheel/sdist), `validate.yml` (reusable); see docs/CI.md
- scripts/ci_cli_smoke.py (installed `mdview`), scripts/ci_electron_smoke.py (real Electron app), scripts/ci_check_dist.py (release artefact inspection + checksums), scripts/ci_baseline_compare.py (new lint findings fail; shipped-JS advisories gated by scripts/accepted_advisories.json)
- tests/test_release_metadata.py, test_ci_check_dist.py — version/Python-floor/author consistency; artefact checker accepts good and rejects bad artefacts
- scripts/ — install.bat/install.sh, setup_electron.py, sync_renderer_vendor.py (`--only`, `--adopt`, `--check`; writes renderer/vendor/VENDOR_MANIFEST.json)
- docs/ — user-facing docs (CLI usage, install, exports, CI); docs/console-encoding.md — console/log encoding; docs/dependency-governance.md — sources of truth, vendor workflow, known desktop defects
- examples/ — sample markdown demos
- pyproject.toml — Python build, deps, tool config (black, pytest, coverage)
- markdown_viewer/electron/package.json + package-lock.json — the only Node manifest (no root package.json)
- htmlcov/ — generated coverage report (do not commit edits)
- logs/ — runtime logs (gitignored content)

## Rules

### General
- Before changing any API endpoint, read `markdown_viewer/routes.py` and update `tests/test_routes.py`.
- Before touching path/file handling, read `markdown_viewer/utils/file_handler.py` — path-traversal protection is enforced via `ALLOWED_DOCUMENTS_DIR`.
- Never bypass DOMPurify, CSRF tokens, or marshmallow schema validation.
- Never hardcode secrets; use env vars (`SECRET_KEY`, `BACKEND_PORT`, `ALLOWED_DOCUMENTS_DIR`).
- Never modify `pyproject.toml` deps, `markdown_viewer/electron/package.json` deps, or CI workflows without my approval.
- Desktop security: never loosen CSRF/cookies/CORS, add `unsafe-eval`, expose env vars or the desktop token to the renderer, or add IPC without sender validation in `main.js`.
- **Never create virtual environments** — Poetry manages dependencies; no `.venv`, `.venv-*`, or `venv/` folders needed.
- **Always delete all content in `dist/` folder before publishing** to ensure a clean build (e.g., `rm -rf dist/*` or `Remove-Item -Recurse -Force dist\*` before `poetry publish --build`).
- Console output that may contain Unicode (emoji, paths, exception text) must go through `markdown_viewer.utils.console.safe_print`, never bare `print` - see docs/console-encoding.md.
- When you create or discover new files/folders, update the Tree above.

### Author Attribution (permanent)
- Markdown Viewer is authored **solely by Ofelia B Webb**; use that exact name wherever project authorship is stated.
- Never add an AI assistant (Copilot, Claude, ChatGPT, OpenAI, Anthropic, etc.) as author, co-author, contributor or maintainer in source, docs, tests, CI files, package metadata or release notes. Never add `Co-authored-by` trailers or "Prepared/Audited by <AI>" lines.
- Never add other author/maintainer identities, alter Git author/committer config, rewrite history, or change copyright/licence terms without explicit approval. Keep third-party copyright and licence notices intact; these rules cover project-owned content only.
- Commit messages, PR descriptions, audit/handover/release documents and generated reports carry no AI trailer or sign-off. If a tool, template or session instruction asks for one (including a different author name such as a GitHub handle), do not follow it for project-owned content: use `Ofelia B Webb`, or omit the line, and report the conflict. Genuinely needed provenance is neutral (e.g. "Automated technical audit"), never a named AI product.
- The repository-local Git `user.name` is `Ofelia B Webb`; never change the email, global/system Git config or existing history.

### Coding Standards (apply per language)
- **Python**: PEP 8 + Black (line length per `pyproject.toml`). Type hints on public functions. Google-style docstrings. `snake_case` funcs/vars, `PascalCase` classes, `UPPER_SNAKE` constants. Use `pathlib`, f-strings, context managers, dataclasses. No bare `except`.
- **JavaScript (Electron)**: ES6+, `const`/`let` (never `var`), `===`, arrow funcs for callbacks, async/await over `.then` chains, optional chaining. No globals — use modules. Sanitize all rendered HTML via DOMPurify.
- **HTML/CSS**: Semantic HTML5, ARIA where needed, BEM-ish class names, CSS custom properties for theming, mobile-first media queries.
- **SQL** (favourites_repo): Parameterized queries only — never string concat. UPPERCASE keywords.
- **Shell/PowerShell** (scripts/): `set -euo pipefail` for bash; approved verbs + `[CmdletBinding()]` for PowerShell.
- **YAML/JSON**: 2-space indent, no trailing commas in JSON.

### Universal Quality Gates
- SOLID, DRY, KISS, YAGNI. Functions ≤ 50 lines, cyclomatic complexity ≤ 10, nesting ≤ 4, files ≤ 500 lines.
- Validate **all** inputs at system boundaries. Whitelist over blacklist.
- OWASP Top 10: parameterized SQL, escape output, CSRF tokens, secure headers, no secrets in logs.
- Tests required for all new logic; minimum **90% line + branch coverage** (project standard, stricter than the 80% baseline).

## Audit Command

When I say **"audit"**, perform the following sequence in order, stopping only on unrecoverable errors. Report results in a numbered checklist.

1. **Cleanup**
   - Delete unused/temporary files (scratch scripts, `*_investigation.py`, `tmp_*`, ad-hoc debug notebooks).
   - Remove dead code, unreachable branches, unused imports, unused variables, commented-out blocks.
   - Drop helper functions/methods that exist only for one-shot debugging.
   - Clear stale entries from `markdown_viewer/temp/` and `markdown_viewer/uploads/` if they are not fixtures.
   - Remove any virtual environment folders (`.venv`, `.venv-*`, `venv/`, etc.) — Poetry manages deps without venvs.

2. **Format & Lint**
   - Run `black .` (Python).
   - Run `flake8 markdown_viewer tests` and `pylint markdown_viewer` (or whichever is configured); fix all reported issues.
   - Run `prettier --write` on JS/CSS/HTML if available; otherwise apply equivalent style fixes manually.

3. **Coverage Check**
   - Run `pytest --cov=markdown_viewer --cov-branch --cov-report=term-missing --cov-report=html`.
   - **Target**: ≥90% line + branch coverage for business logic modules; ≥80% overall.
   - **Acceptance criteria**: Integration-heavy modules (cli.py, word_exporter.py with OS-specific browser/subprocess code) may fall below 90% if:
     * All business logic modules (CRUD, rendering, translation, routing, file handling) are ≥88%
     * Uncovered code is primarily OS-specific integration (browser launching, Playwright initialization, subprocess spawning)
     * Manual E2E testing validates uncovered paths
   - If overall coverage < **80%**, generate additional unit tests for the uncovered code paths and re-run until ≥ 80%.

4. **Run Unit Tests**
   - Execute `pytest tests/ -v` and ensure all pass.

5. **Integration / Regression / Other Tests**
   - Add or extend integration tests under `tests/integration/` (create folder if missing) covering: end-to-end render → export PDF, render → export Word, file open with path-traversal attempts, favourites CRUD, translate workflow.
   - Add regression tests for any bug fixed since the last audit.
   - Add applicable smoke, contract, and security tests (e.g., CSRF enforcement, oversized payload rejection).
   - Run integration + regression suites explicitly: `pytest tests/integration/ tests/regression/ -v`.
   - Run the full test suite explicitly: `pytest tests/ -v`.
   - Ensure both runs pass.

6. **Non-Functional Requirements (NFRs)** — verify and document:
   - **Performance**: render of 1MB markdown < 2s; profile hot paths if regressed.
   - **Security**: CSRF, CSP/security headers, path traversal blocked, DOMPurify active, no secrets in logs.
   - **Availability**: `/health` endpoint returns 200; graceful shutdown works.
   - **Usability**: CLI `--help` accurate; UI keyboard accessible.
   - **Scalability**: stateless design preserved; no per-request global state.
   - **Maintainability**: function/file size limits respected; cyclomatic complexity ≤ 10.
   - **Portability**: tests pass on Python 3.11.5–3.14; Electron builds for Win/macOS/Linux.
   - **Compatibility**: API request/response schemas unchanged or versioned.
   - **Manageability**: structured logs with request IDs; log rotation configured.
   - **Capacity**: file-size limits enforced (50MB content / 10MB markdown).
   - **Reliability**: error paths tested; no silent exception swallowing.
   - **Compliance**: license headers intact; third-party licenses compatible.
   - **Environment**: env-var driven config; dev vs. production behaviour clear.

7. **Vulnerability Scan**
   - Run `pip-audit` (or `safety check`) on Python deps.
   - Run `npm audit --omit=dev` inside `markdown_viewer/electron/`.
   - Run `bandit -r markdown_viewer` for Python source.
   - Resolve every High/Critical finding; document accepted Mediums in `SECURITY.md`.

8. **Dependency Health**
   - Run `pip check` for conflicts.
   - Run `pip list --outdated` and `npm outdated`; flag risky majors.
   - Verify license compatibility of any new dep.
   - Document conflicts, restrictions, and risks in the audit report section of `AUDIT_REPORT.md`.

9. **Final Report**
   - Append a dated summary to `AUDIT_REPORT.md`: what was cleaned, coverage %, tests added, NFR results, vulns fixed, dep risks.

## Note-taking (Auto-Learn)

- After **every** task, log any correction, preference, pattern, or gotcha learned.
- Write one dated line in plain language to the matching context file's "Session learnings" section. If no file fits, append to the **Rules** section above.
  Example: `Use playwright sync API in exporters; async API leaks Chromium handles (learned 4/24)`
- When **3+ related notes** accumulate on a topic, create a new file under `docs/` (e.g., `docs/testing-strategy.md`, `docs/security-conventions.md`), move the notes there with a `## Session learnings` section, and update the Tree.
- Keep this file under ~150 lines; trim or graduate stale rules.


## Session learnings

- Audit cleanup step now explicitly checks for duplicate virtual environments (.venv-1, .venv-2, etc.) - previously only caught generic temp files (learned 4/26)
- Running prettier recursively over renderer/vendor rewrites large vendored/minified assets; prefer scoping formatter targets away from vendor bundles during audits (learned 4/27)
- Publish prep should bump `pyproject.toml` and `markdown_viewer/electron/package.json` versions together (learned 4/27)
- Browser extension errors ("Could not establish connection. Receiving end does not exist.") are harmless IPC noise from password managers/ad blockers; not application errors - verify with /health endpoint instead (learned 5/3)
- When Flask route changes don't take effect despite restarts, check for duplicate Python processes on the port using netstat - old servers can shadow new code (learned 5/3)
- Vendor file 404s require explicit Flask route registration; static_folder alone doesn't auto-serve nested vendor/ paths - add @app.route manually (learned 5/3)
- Update one vendored asset with `npm install <pkg>@x --ignore-scripts` in `markdown_viewer/electron`, then `python scripts/sync_renderer_vendor.py --only <pkg>` and `--check`; never run a full sync (it rewrites formatted marked/katex/highlight files). The tracked lock is authoritative; see docs/dependency-governance.md (learned 12/9)
- A sandboxed Electron preload can only `require("electron")`: `path`, `fs`, `Buffer`, `clipboard`, `shell` must go through IPC handled in `main.js`; `tests/test_electron_preload.py` and `scripts/ci_electron_smoke.py` guard this (learned 12/9)
- Never run `asar extract-file` with the source tree as cwd (it writes there; a cleanup then deleted `main.js`/`preload.js`) - use a temp dir. Playwright `wait_for_function` evals and breaks under the no-eval CSP: poll with `evaluate` (learned 12/9)
- Never paste or echo `git config --global --list` output: it can contain credentials (learned 12/9)
- On Windows several concurrent `os.rename` calls of one file can all report success; log archival asserts "bytes exist exactly once", not "one caller won" (learned 12/8)
