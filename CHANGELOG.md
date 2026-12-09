# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0] - 2026-12-09

### Breaking changes
- **Python 3.9 and 3.10 are no longer supported.** The minimum is now **Python 3.11.5** (supported range `>=3.11.5,<3.15`). `pip install` refuses older interpreters. 3.11.5 is required because the patched `soupsieve` releases need it.
- **Desktop (Electron) launch and authentication changed.** The desktop window now authenticates to the backend with a per-launch token that only the launcher can share. Start it with `python -m markdown_viewer --desktop [file]`. Starting the backend and `npm start` separately no longer gives full rendering: the backend refuses the requests and the app shows a "Limited preview" warning.
- **Node.js 22.12 or newer is required** for the desktop app (Electron 45), and the Electron binary is no longer fetched at `npm install` time (`npm start` fetches it on first launch, checksum-verified).
- **Renderer API:** `window.electronAPI.getEnv()` was removed. Only `window.electronAPI.backendPort` is exposed. Custom renderer code that read other environment variables must be changed.
- **Content-Security-Policy:** the bundled renderer no longer allows `'unsafe-eval'`. Custom renderer scripts that use `eval` or `new Function` stop working.
- **Pillow and urllib3 are no longer dependencies** of the package. Code that relied on them being installed transitively must declare them itself.
- **The root `package.json` was removed.** `markdown_viewer/electron/package.json` and its lock file are the only Node manifest.

### Added
- `python -m markdown_viewer --desktop` launcher, which starts the backend and Electron with a shared 256-bit per-launch token (`markdown_viewer/desktop_auth.py`).
- Visible **"Limited preview"** banner and status message when the backend cannot render a document, replacing the previous silent fallback to the client-side renderer.
- Encoding-safe console output (`markdown_viewer.utils.console.safe_print`) with ASCII fallbacks for legacy Windows code pages.
- Tracked `markdown_viewer/electron/package-lock.json`, a vendored-asset manifest with SHA-256 hashes (`VENDOR_MANIFEST.json`) and `scripts/sync_renderer_vendor.py --check` / `--only` / `--adopt`.
- Automated validation (GitHub Actions): a pull-request matrix, a manual Windows/Linux/macOS x Python 3.11-3.14 matrix, a Windows desktop job that launches the real Electron app and the packaged build, and release-artefact validation. Installed-CLI smoke tests run under code pages 437, 850 and 1252.
- A security-advisory gate that fails on any shipped-JavaScript advisory that is not recorded, with its exposure analysis, in `scripts/accepted_advisories.json`.
- Documentation: `docs/CI.md`, `docs/console-encoding.md`, `docs/dependency-governance.md`, and upgrade notes in `docs/INSTALLATION.md`.

### Fixed
- **Windows console encoding:** `mdview` no longer exits with code 2 after a successful render when the console cannot encode characters such as the check-mark emoji (for example CP1252, CP437 or ASCII output).
- **Log encoding:** the log file is written as UTF-8. An existing legacy-encoded log is preserved as `.legacy` and a fallback `logs/markdown_viewer.utf8.log` is used if it cannot be moved.
- **Desktop CSRF failure:** backend requests from the desktop window no longer fail with HTTP 400, so Mermaid, subscript/superscript, server-side Markdown extensions and PDF/Word export work in the desktop app.
- **Sandboxed preload:** the preload no longer depends on Node modules (`path`, `fs`, `Buffer`, `clipboard`, `shell`) that are unavailable under `sandbox: true`. Path helpers are pure JavaScript; clipboard and external links go through validated IPC.
- **Renderer start-up under a no-eval policy:** the legacy-browser check no longer uses `new Function`.
- The desktop About dialog now shows the real application version.

### Security
- **Electron 28.3.3 -> 45.6.1** (28.3.3 carried 45 published advisories; 45.6.1 has none).
- **electron-builder 24 -> 26.18.1**, clearing the critical and most high build-chain advisories.
- **DOMPurify 3.5.1, Mermaid 11.17.2 (was 11.14.0), Axios 1.22.0 (was 1.8.4)**, Werkzeug `>=3.1.9`, pymdown-extensions `>=11.0.1` (ReDoS fix), and a patched `soupsieve`.
- **Desktop authentication:** constant-time validated per-launch token, never exposed to the renderer, URLs or logs; browser-mode CSRF is unchanged.
- **IPC sender validation:** every IPC handler accepts only the bundled renderer's top frame; inputs are validated.
- **Navigation restrictions:** new windows are denied, navigation away from the bundled UI is blocked, and only `http`, `https` and `mailto` links open in the system browser.
- **Environment access:** the renderer can no longer read arbitrary environment variables.
- **CSP hardening:** `'unsafe-eval'` removed from the renderer policy.
- `nodeIntegration: false`, `contextIsolation: true` and `sandbox: true` are unchanged.

### Changed
- Python dependency floors and lock file refreshed for the new Python minimum; development tooling raised (`black >=26.3.1`).
- Dependency versions are now verified for consistency across `pyproject.toml`, the npm lock file and the vendored assets.
- Project-owned version declarations (Python package, Electron package and lock, desktop About dialog) are synchronised and checked by a test.
- Author attribution corrected: Ofelia B Webb is the sole author in all project documents and metadata.

### Removed
- Python 3.9 and 3.10 support; Pillow and urllib3 as direct dependencies; the root `package.json`; the `getEnv` renderer API; `'unsafe-eval'` from the renderer CSP.

### Known limitations
- **Desktop file-opening race:** a file passed on the command line may be sent before the renderer is ready and not open (pre-existing, deferred). Use File > Open.
- **Package size:** the packaged desktop app bundles the whole `node_modules` tree (about 140 MB); size optimisation is deferred.
- **Accepted security advisories** (reasons, exposure and mitigations in `scripts/accepted_advisories.json` and `docs/dependency-governance.md`):
  - KaTeX GHSA-238p-pmpm-9mq7 (low), including the KaTeX copy inside Mermaid.
  - Seven DOMPurify advisories in the DOMPurify 3.4.12 bundled inside Mermaid, none reachable because Mermaid never enables the affected options. Moving to Mermaid 12 is deferred.
  - Build-time `tar` (7.5.x, high) and other electron-builder dependencies: not shipped, used only to build; a transitive major upgrade was not forced.
- **Test coverage:** combined line and branch coverage is 88% against the 90% project target. This is a documented release exception; `word_exporter.py` is the lowest-covered module (about 74%).
- **Platforms:** desktop validation is Windows only. Linux and macOS desktop builds and macOS in general are not validated by this release's own testing; the Windows installer is unsigned.
- The Flask response-header Content-Security-Policy for browser mode still lists `'unsafe-eval'` and `'unsafe-inline'` for scripts (unchanged from earlier releases).

## [1.3.7] - 2026-05-04

### Added
- **Example Files**: Added `TABLE_BEFORE_TOC.md` demonstrating table placement before TOC marker
  - Validates proper TOC placement when content precedes the `[TOC]` marker
  - Shows summary table with document metadata
  - Tests multi-level heading hierarchy in generated TOC

### Changed
- **Documentation**: Updated `PUBLISH_CHECKLIST.md` with comprehensive v1.3.7 workflow
  - Added author verification checklist (Ofelia B Webb)
  - Enhanced build and test procedures
  - Included detailed release notes template
  - Added quick publish commands for streamlined workflow

### Fixed
- **Repository Cleanup**: Removed test and debug artifacts
  - Deleted test virtual environments (`test_debug_venv/`, `test_venv_old/`)
  - Removed test scripts (`test_simple_local.ps1`, `test_upgrade_scenario.ps1`)
  - Cleaned up test export files from examples folder
  - Updated `.gitignore` to prevent future test artifacts

## [1.3.6] - 2026-05-03

### Added
- **Version Display**: App version now shown in UI toolbar next to Translate button
  - Dynamically fetched from `/api/health` endpoint
  - Displays as subtle badge (e.g., "v1.3.6") with tooltip
  - Auto-updates when user upgrades package
- **Playwright Info Banner**: Helpful banner appears when Playwright browsers not installed
  - Informs users about PDF & Word export capabilities
  - Shows exact command to enable features: `playwright install chromium`
  - Dismissible with × button (remembers preference in localStorage)
  - Smooth slide-down animation for polished UX
  - Test mode available via `?test-banner` URL parameter
- **Better Error Messages**: Improved error handling for Word/PDF export
  - Detects missing Playwright browsers and provides clear installation instructions
  - Context-aware error messages for timeout issues
  - Guides users to exact fix command instead of cryptic errors

### Fixed
- **Word Export Performance**: Improved reliability and speed
  - Changed Playwright wait condition from `networkidle` to `domcontentloaded`
  - Increased timeout from 30s to 60s as safety net
  - Reduced rendering wait from 5s to 2.5s
  - Fixes "Page.goto: Timeout 30000ms exceeded" errors caused by slow external resources
  - More reliable for local file:// protocol
- **Export Button Visibility**: Both PDF and Word export buttons now hidden when Playwright not installed
  - Previously only PDF button was conditionally shown
  - Consistent UX: users only see features they can use
  - Prevents confusion from clicking unavailable features

### Changed
- **Version Badge Styling**: Made version display more prominent (increased opacity, added background)
- **Health Endpoint**: Now includes version number in response for frontend display

## [1.3.5] - 2026-05-03

### Fixed
- **Server Reuse Bug**: Fixed critical issue where upgrading from v1.3.3 or earlier would reuse the old server process, causing vendor files to return 404
  - Added `_server_is_current_version()` health check to detect outdated servers missing the vendor route
  - CLI now automatically kills and restarts outdated server processes before launching
  - Server version check uses `/vendor/purify.min.js` HEAD request (200 = current, 404 = outdated)
  - Prevents "vendor files not found" errors after pip upgrade without manual `--stop`

## [1.3.4] - 2026-05-03 [YANKED]

**Note**: Version 1.3.4 was yanked due to server reuse bug. Use 1.3.5 instead.

### Fixed
- **Vendor JavaScript Loading**: Fixed 404 errors for vendor libraries (axios, marked, mermaid, katex, purify)
  - Added missing Flask route `/vendor/<path:filename>` in `app.py` to serve vendor assets
  - All frontend libraries now load correctly from local vendor directory
  - Added cache headers (`Cache-Control: public, max-age=31536000`) for optimal performance
- **Content Security Policy (CSP)**: Eliminated inline script violation in browser UI
  - Moved legacy browser check from inline `<script>` tag to external `scripts/legacy-check.js`
  - Application now fully compliant with strict CSP headers
  - Zero CSP violations in browser console

### Security
- **Comprehensive Audit**: Completed full 9-step audit per AGENTS.md workflow
  - 85% test coverage (468/468 tests passing)
  - 0 High/Critical vulnerabilities (pip-audit, bandit, npm audit)
  - Code quality: 9.77/10 (Pylint)
  - All security headers validated (CSP, X-Frame-Options, X-Content-Type-Options)

## [1.3.3] - 2026-04-27

### Added
- **Integration Test Suite**: Added end-to-end tests under `tests/integration/` for render/export workflows, favourites CRUD/search, translation, and security controls.
- **Regression Test Suite**: Added persistent bug-guard tests under `tests/regression/` for known issues (Word export port handling, vendor/CSP regressions, image endpoint filtering, and path handling).
- **Renderer Vendor Guardrails**: Added `scripts/sync_renderer_vendor.py` and `tests/test_renderer_vendor.py` to keep browser assets local and assert no CDN/source-map regressions.

### Changed
- **Audit Workflow**: Updated `AGENTS.md` audit command to explicitly run both `pytest tests/integration/ tests/regression/ -v` and `pytest tests/ -v`.
- **Renderer Assets**: Refreshed vendored frontend assets in `markdown_viewer/electron/renderer/vendor/` and aligned local loading expectations with CSP-safe behavior.

### Fixed
- **Lint Hygiene**: Resolved integration-test lint issues (unused imports) so `flake8 markdown_viewer tests` passes cleanly for publish validation.
- **Release Readiness Docs**: Updated audit/security documentation to capture current scan outcomes and accepted risk notes before publish.

## [1.3.2] - 2026-04-26

### Fixed
- **Word Export**: Port-independent image URL resolution
  - Fixed bug where Word export failed when backend ran on non-5000 ports (5050, 8080, etc.)
  - Now converts relative `/api/image` URLs to absolute `http://localhost:{PORT}/api/image` URLs
  - Backend port is read from `BACKEND_PORT` environment variable and passed to exporter
  - Added 5 regression tests validating multi-port functionality
- **PDF Export**: Local images now embed correctly in PDFs instead of appearing as broken links
  - Added `_embed_local_images()` method to convert local file paths to base64 data URLs
  - Resolves relative image paths using markdown file location as base path
  - Supports all common image formats (PNG, JPG, JPEG, GIF, WebP, SVG, BMP)
- **PDF Export**: Added automatic footer with generation timestamp and page numbers
  - Footer shows "Generated by Markdown Viewer on [date] at [time] - Page X of Y"
  - Bottom margin increased to 1.5cm to accommodate footer
- **Word Export**: Complete rewrite using Playwright for browser-quality rendering
  - Math formulas (KaTeX) and Mermaid diagrams now render perfectly in Word documents
  - Screenshots of rendered elements are captured and embedded as high-quality images
  - Improved image handling with proper path resolution for relative and absolute paths
  - Enhanced formatting with proper heading styles, code blocks, tables, and lists
  - Line spacing improvements for better readability

### Changed
- PDF exporter now accepts `base_path` option for resolving relative image paths
- Word exporter now uses Playwright for consistent rendering across formats
- Improved logging for image embedding operations in both PDF and Word exporters

### Security
- **Fixed High-severity finding**: Added `usedforsecurity=False` to MD5 hashing for cache fingerprints
  - MD5 used only for non-cryptographic purposes (content hashing for screenshot cache)
  - Resolves bandit B324 security warning
- **Hardened path handling**: Uses `tempfile.gettempdir()` instead of hardcoded `/tmp` for cross-platform compatibility
- **Safe subprocess calls**: Replaced `subprocess.Popen(shell=True)` with `os.startfile()` for browser launching
- **Vulnerability scan**: 0 High/Critical vulnerabilities (pip-audit, bandit, npm audit)

### Testing
- Achieved 83% overall test coverage (370 tests, 100% pass rate)
- Added 5 regression tests for Word export port fix (`test_word_export_port_fix.py`)
- Added comprehensive unit tests for database operations (93% coverage)
- Fixed 3 PDF export test failures (mock signature issues)
- Code quality: Black formatted, Pylint score 9.86/10, flake8 clean

### Documentation
- Added AUDIT_REPORT.md with comprehensive quality audit findings (2 audit runs)
- Added AGENTS.md with coding standards and 9-step audit workflow
- Updated README.md with clearer documentation
- Cleaned database files from git tracking

## [1.3.0] - 2026-04-12

### Fixed
- **Mermaid Diagrams**: Upgraded from v10 to v11 for better compatibility
  - Switched from deprecated `startOnLoad` to per-diagram `mermaid.render()` with error isolation
  - Added HTML entity decoding to handle pipeline-encoded characters
  - Set `securityLevel: 'loose'` to support `%%{init}%%` directives and HTML labels
  - Graceful fallback with error details if diagram rendering fails

### Added
- **CLI**: `--serve` flag to explicitly open the file-picker dashboard
- **CLI**: Running `mdview` with no arguments in terminal now opens dashboard instead of prompting
- **Security**: HTTP security headers on all Flask responses
  - Content-Security-Policy (CSP)
  - X-Frame-Options
  - X-Content-Type-Options
  - Referrer-Policy
  - Permissions-Policy
- **Security**: Cache-control headers (`no-store`, `no-cache`) on dashboard route

### Changed
- Improved error handling in translation endpoint (sanitized error messages, no internal details leaked)
- Fixed `--serve` flag being ignored when file argument was also provided

### Testing
- Added 8 new tests for security headers and dashboard mode (224 total tests)

## [1.2.0] - 2026-04-12

### Added
- `--browser` CLI argument: open the viewer in a specific browser by name (e.g. `firefox`, `chrome`, `msedge`, `iexplore`, `brave`, `safari`, `opera`) or by full executable path — useful in corporate environments with security restrictions
  - Uses Python's `webbrowser` module as primary; falls back to a direct subprocess call for full executable paths not registered in the module
  - Defaults to the system default browser (existing behaviour unchanged)

### Fixed
- Cross-browser compatibility: viewer now works correctly in Firefox, Edge, Brave, Safari, and Opera — not just Chrome
  - `api.js`: `BACKEND_URL` now derived from `window.location.origin` instead of hardcoded `localhost:5000`, so any port works in any browser
  - `browser-shim.js`: clipboard copy uses `document.execCommand` synchronously first (within the user-gesture context) with the async Clipboard API as a fallback — fixes silent failures in Firefox and Safari
  - `main.css`: added Firefox 64+ scrollbar CSS (`scrollbar-width`, `scrollbar-color`) alongside existing `::-webkit-scrollbar` rules
  - `index.html`: added `'unsafe-eval'` to CSP `script-src` (required by Mermaid's internal `new Function()` in Firefox); added a legacy browser detection block that shows a clear "Browser Not Supported" message for IE 11 and older instead of a broken white page

### Security
- Updated CDN pins: `dompurify` 3.0.0 → 3.2.3, `axios` 1.6.0 → 1.8.4, `marked` 11.0.0 → 15.0.0, `mermaid` 10.6.0 → 10.9.3
- Removed unused unofficial NPM packages: `marked-mermaid` (never referenced in code) and `isomorphic-dompurify` (unused in browser context)

### Changed
- `pyproject.toml`: relaxed `^` version constraints on `chardet`, `python-docx`, `python-markdown-math`, `pytest`, `pytest-cov`, and `flake8` to `>=` to allow newer compatible versions
- Electron `package.json` version aligned to `1.2.0`

### Fixed (code quality)
- `content_translator.py`: `results` list typed as `List[Optional[str]]` and joined with `"".join(r or "" for r in results)` — the previous `[None] * n` + `"".join(results)` would raise `TypeError` at runtime if any parallel slot remained unfilled
- `file_handler.py`: `read_file`, `get_file_info`, and `list_markdown_files` signatures updated to `Union[str, Path]` to match their implementations and eliminate mypy type errors
- Stripped 24 trailing-whitespace violations from Python source files (including inside CSS/HTML template strings that Black normally skips)
- Added `.flake8` configuration file with `extend-ignore = E203,E501` to eliminate false positives from Black's slice formatting style
- Removed generated CLI export artefacts (`output.html`, `readme.html`, `readme.docx`, `readme.pdf`, `cov_output.txt`) from repository and added them to `.gitignore`
- Added `logs/` to `.gitignore`

## [1.1.3] - 2026-04-11

### Security
- Replaced `deep-translator` dependency with a direct call to the MyMemory REST API using Python stdlib `urllib` — eliminates PYSEC-2022-252 (2022 supply-chain advisory that blanket-flagged all `1.x` with no fix version), reducing the attack surface and removing one third-party dependency entirely

### Fixed
- Server no longer shuts down when the browser tab is refreshed or navigates — the `pagehide` event was firing on every refresh, killing the background Flask server after the first reload
- `--export-pdf` and `--export-word` now accept a directory as the output path and automatically append the correct filename (e.g. `mdview readme.md --export-word c:\dev\` saves to `c:\dev\readme.docx`) instead of crashing with `PermissionError`
- Added `-p`/`--port` flag and CI/CD headless auto-detection to README CLI Reference section
- Test `test_main_opens_browser_by_default` now correctly patches `sys.stdout.isatty` to simulate an interactive terminal

### Changed
- Root `package.json` version aligned to `1.1.3`

## [1.1.2] - 2026-04-11

### Security
- Fixed 22 CVEs across 11 packages: flask (CVE-2026-27205), flask-cors (CVE-2024-6839/6844/6866), werkzeug (CVE-2025-66221, CVE-2026-21860/27199), urllib3 (5 CVEs including decompression bombs and SSRF), requests (CVE-2026-25645), pillow (CVE-2026-25990), markdown (CVE-2025-69534), pymdown-extensions (CVE-2025-68142), marshmallow (CVE-2025-68480), pygments (CVE-2026-4539), black (CVE-2024-21503, CVE-2026-32274)

### Changed
- Upgraded `flask` 2.3.3 → 3.1.3
- Upgraded `flask-cors` 4.0.2 → 6.0.2
- Upgraded `werkzeug` 3.0.6 → 3.1.8
- Upgraded `urllib3` 2.2.3 → 2.6.3
- Upgraded `requests` 2.32.4 → 2.33.1
- Upgraded `pillow` 11.3.0 → 12.2.0 (Python 3.10+); 11.x retained for Python 3.9
- Upgraded `markdown` 3.7 → 3.10.2
- Upgraded `pymdown-extensions` 10.15 → 10.21.2
- Upgraded `marshmallow` 3.22.0 → 4.3.0
- Upgraded `pygments` 2.19.2 → 2.20.0
- Upgraded `black` (dev) 23.12.1 → 26.3.1 (Python 3.10+); 24.3.0+ retained for Python 3.9
- Updated CDN: `katex` 0.16.9 → 0.16.45
- Updated CDN: `highlight.js` 11.9.0 → 11.11.1
- Added Python 3.14 support; updated all classifiers and constraints

### Fixed
- All hardcoded Python 3.8 minimum references updated to 3.9 (setup.py runtime check, docs, examples)

## [1.1.1] - 2026-04-10

### Changed
- Updated development status to Production/Stable
- Added `pytest_out.txt` to `.gitignore`
- Removed stale build artifacts from repository

## [1.1.0] - 2026-04-10

### Added
- `mdview <file>` browser mode: opens the file directly in the browser with a single command
- Detached background server: terminal returns immediately after the browser opens; server keeps running silently for subsequent calls
- Auto-reloader: Flask server watches source files and restarts automatically when code changes (no manual server kill needed during development)

### Fixed
- Emoji and special characters now render correctly — `chardet` was misidentifying UTF-8 files as Windows-1252; UTF-8 is now always tried first
- Welcome screen no longer flashes before the file loads when opening via `mdview <file>`
- Export dialogs no longer show a success popup; the status bar updates silently, alert only shown on failure
- Background server no longer opens a visible console window on Windows (`CREATE_NO_WINDOW` flag)
- CSRF cookie no longer carries the `Secure` flag over plain HTTP, fixing authentication failures in Firefox and other strict browsers
- Files outside the home directory (e.g. `C:\dev\`) are no longer blocked with 403

## [1.0.0] - 2026-04-07

### Added
- Initial release of Markdown Viewer
- Rich markdown rendering with GFM support
- Mermaid diagram rendering (flowcharts, sequence diagrams, pie charts, Gantt charts)
- Math equation support with KaTeX
- Syntax highlighting for 180+ programming languages
- PDF export using Playwright
- Microsoft Word (.docx) export
- Content translation to 15+ languages
- Copy all content feature
- Share via email functionality
- Electron-based cross-platform desktop UI
- Flask backend API
- Poetry-based dependency management
- Keyboard shortcuts (Ctrl+O, Ctrl+Shift+C, etc.)
- Comprehensive documentation
- Example markdown files
- Installation scripts

### Features
- **Markdown Processing**
  - Tables support
  - Task lists
  - Blockquotes
  - Code blocks with syntax highlighting
  - Footnotes
  - Definition lists
  - Emoji support

- **Export Capabilities**
  - High-quality PDF generation
  - Word document with preserved formatting
  - Automatic diagram and math rendering in exports

- **Translation**
  - Auto-detect source language
  - Preserve markdown formatting
  - Support for code blocks during translation

- **User Interface**
  - Clean, modern design
  - Responsive layout
  - Loading indicators
  - Status bar with file info
  - Modal dialogs
  - Welcome screen

### Technical Details
- Python backend with Flask
- Electron frontend
- Poetry for Python dependency management
- npm for JavaScript dependencies
- Cross-platform support (Windows, macOS, Linux)

### Documentation
- README with full feature description
- Installation guide
- Quick start guide
- Comprehensive example document
- API reference
- Contributing guidelines

## [Unreleased]

### Planned Features
- Dark mode theme
- Custom CSS themes
- Live preview while editing
- Plugin system
- Cloud sync
- Collaborative editing
- PlantUML support
- More diagram types
- Custom export templates
- Browser extension
- Mobile app (iOS/Android)
- WebDAV support
- Git integration
- Search functionality
- Recent files list
- Drag and drop file support
- Multiple file tabs
- Split view
- Auto-save
- Version history

### Known Issues
- PDF export requires Playwright browsers to be installed separately
- Translation requires internet connection
- Some complex Mermaid diagrams may need syntax adjustment
- Large files (>10MB) may take longer to process
- Image paths must be absolute or URLs for export

### Improvements Needed
- Optimize loading time for large files
- Add progress indicators for long operations
- Improve error messages
- Add more language support for translation
- Better handling of relative image paths
- Add undo/redo functionality
- Improve accessibility

---

For upgrade instructions, see [INSTALLATION.md](docs/INSTALLATION.md).

For full documentation, see [README.md](README.md).
