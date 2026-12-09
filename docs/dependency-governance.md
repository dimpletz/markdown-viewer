# Dependency governance

## Source of truth

| What | Authoritative file | Notes |
|------|--------------------|-------|
| Python runtime dependencies and the supported Python range (`>=3.11,<3.15`) | `pyproject.toml` | `poetry.lock` pins the dev/CI resolution; users resolve with pip. |
| Desktop (Electron) dependencies | `markdown_viewer/electron/package.json` + tracked `package-lock.json` | The only Node manifest. A root `package.json` must not exist (it had no working build and would drift; `scripts/sync_renderer_vendor.py --check` fails if it reappears). |
| Shipped renderer JavaScript | `markdown_viewer/electron/renderer/vendor/` + `VENDOR_MANIFEST.json` | Versions and SHA-256 hashes; no CDN, no source-map directives. |
| Reviewed, accepted advisories | `scripts/accepted_advisories.json` | Each entry records affected/patched ranges, the source, the exposure analysis, mitigations and a review date. |

## Updating a vendored asset

```text
cd markdown_viewer/electron
npm install <package>@<version> --ignore-scripts      # updates package.json and the lock
cd ../..
python scripts/sync_renderer_vendor.py --only <package>   # copies just that asset
python scripts/sync_renderer_vendor.py --check            # must report "consistent"
pytest tests/test_vendor_consistency.py tests/test_dompurify_security.py tests/test_mermaid_axios_security.py
```

Use `--only`: a full sync rewrites the prettier-formatted marked, KaTeX and highlight.js files in
minified form. `--adopt <package>` records the currently vendored files in the manifest without
copying (used once to start tracking packages).

## Electron and the build chain

- Electron supports the latest three stable majors; the app targets the newest stable line (45.x).
  Electron 45 does not download its binary at `npm ci` time: run `node node_modules/electron/install.js`
  (checksum-verified against the npm package) or let `npm start` do it on first launch.
- electron-builder is `^26.18.1`. Its transitive `tar` (7.5.x, used to extract the downloaded
  Electron/builder toolsets and to create archives) still has advisories fixed only in `tar` 8.x;
  that is a build-time-only dependency (not packaged) and overriding a transitive major was not
  authorised. See "Residual advisories" below.
- When bumping, run `scripts/ci_electron_smoke.py`, an `electron-builder --dir` build plus
  `scripts/ci_electron_smoke.py --packaged`, `npm audit` and `scripts/ci_baseline_compare.py`.
- Never extract files from a packaged `app.asar` into the source tree (`asar extract-file` writes to
  the current directory).

## Desktop authentication

The desktop window is loaded from `file://`, so the `SameSite=Strict` session cookie is never sent to
the `http://localhost` backend and the double-submit CSRF check cannot succeed. Instead of loosening
the cookie or exempting routes:

1. `python -m markdown_viewer --desktop` generates a 256-bit token (`secrets.token_urlsafe(32)`),
   puts it in `MARKDOWN_VIEWER_DESKTOP_TOKEN` for the backend (same process) and the Electron child
   only, and removes it from its own environment afterwards.
2. The Electron main process reads and deletes the variable before any window exists, and adds the
   `X-MDV-Desktop-Token` header to requests to `http://localhost:<port>/api/*` made by frames of the
   bundled renderer. The renderer, the preload and Markdown content never see the token.
3. `markdown_viewer/desktop_auth.py` validates it with a constant-time comparison. A valid token
   authenticates that request; a wrong token, or any token when desktop mode is off, is a 403; no token
   falls through to the unchanged CSRF check, so browser mode behaves exactly as before.
4. If the backend refuses a render, the renderer shows a banner and status message ("Limited
   preview") instead of silently presenting the client-side fallback as a full render.

Residual: any process of the same OS user can read another process's environment, as with any
per-launch secret passed this way; the token only protects against other users, web pages and
cross-origin requests. Running the backend and `npm start` by hand (without `--desktop`) now yields the
visible "Limited preview" warning because no token is shared.

## Python dependencies

- The supported range is `>=3.11.5,<3.15`. 3.11.5 is the floor because the patched `soupsieve` 4.x
  releases require it; `poetry.lock` resolves `soupsieve` 4.1.4.
- Pillow and urllib3 are not runtime dependencies (nothing in the package imports them).
  urllib3 stays in the dev group only.
- `pymdown-extensions >=11.0.1` (ReDoS fix) and `werkzeug >=3.1.9` are minimum floors.
- Python 3.9 and 3.10 are no longer supported; `pip install` refuses them through `Requires-Python`.
- `tests/test_release_metadata.py` fails if the Python package version, the Electron package and lock
  versions, the desktop About dialog, the Python floor in `pyproject.toml` / `poetry.lock` /
  `setup.py`, or the author metadata drift apart. Bump the Python and Electron versions together
  (`npm version <x.y.z> --no-git-tag-version` in `markdown_viewer/electron` updates package and lock).

## Residual advisories and accepted risks (2.0.0 review, 2026-12-09)

| Component | Advisories | Exposure | Status |
|-----------|-----------|----------|--------|
| KaTeX 0.16.45 and the KaTeX 0.16.47 inside Mermaid | GHSA-238p-pmpm-9mq7 (low) | Needs existing prototype pollution *and* `trust`; `trust` is never enabled | Accepted (register) |
| DOMPurify 3.4.12 inside Mermaid | 7 advisories | Need `IN_PLACE`, `SAFE_FOR_TEMPLATES` or an XHTML parser; Mermaid enables none (tests assert this) | Accepted (register) |
| soupsieve | GHSA-mmhr-3c5m-f64f, GHSA-6655-6qjp-jx7x, GHSA-7g44-g9rc-x53w | Fixed in the 4.x line, which the 3.11.5 floor makes available; the lock resolves 4.1.4 | Resolved |
| `tar` 7.5.x (electron-builder 26, build time only; high) | node-tar advisories fixed in 8.x | Extracts checksum-verified toolsets while building; builds run from the locked tree on clean CI runners; the release-artefact job asserts `tar` and electron-builder are not inside the packaged `app.asar`. A transitive major upgrade was not forced | Accepted conditionally (documented here, `SECURITY.md`) |
| glob / minimatch / @electron/asar / rimraf / temp (electron-builder chain) | moderate | Build time only; not shipped | Accepted with the `tar` entry |

`npm audit --omit=dev` reports 2 low findings (KaTeX, via Mermaid). The full `npm audit` also
reports the build-time items above. Re-run both whenever the lock file changes; do not add an
advisory to `scripts/accepted_advisories.json` without recording its affected range, source,
exposure analysis and mitigations.

## Remaining limitations

- The packaged app bundles the whole `node_modules` tree (about 140 MB `app.asar`) although the
  renderer loads only the vendored copies. Deferred.
- A file passed on the command line may be sent to the renderer before it is ready, so it may not
  open (pre-existing). Deferred.
- Mermaid 12 (which would remove both embedded-library acceptances) is deferred.
- Combined test coverage is 88% against the 90% project target, a documented release exception.
- Desktop validation covers Windows only; macOS and Linux desktop builds are not validated.

