# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 2.0.x   | :white_check_mark: |
| < 2.0   | :x:                |

## Security Best Practices

### Before First Run

1. **Generate a strong SECRET_KEY**:
   ```bash
   python -c 'import secrets; print(secrets.token_hex())'
   ```
   Set this in your environment:
   ```bash
   export SECRET_KEY='your-generated-key-here'
   ```

2. **Set the environment** to production when deploying:
   ```bash
   export FLASK_ENV=production
   export NODE_ENV=production
   ```

### Network Security

- The Flask backend binds to `127.0.0.1` (localhost only) for security
- CORS is restricted to localhost and Electron app origins
- Never expose the backend to `0.0.0.0` in production

### File Access

- The application validates file paths to prevent path traversal attacks
- Only markdown files with approved extensions are processed
- Consider implementing an allowed base directory for additional security

### Electron Security

The Electron app implements critical security settings:
- `nodeIntegration: false` - Node.js APIs not available in renderer
- `contextIsolation: true` - Isolates renderer from Node.js
- `sandbox: true` - Renderer runs in sandboxed process
- Safe IPC communication via preload script: only whitelisted channels, and every handler accepts only the bundled renderer's top frame
- Backend authentication from the desktop window uses a per-launch token held by the main process (never exposed to the renderer); browser mode keeps normal CSRF
- The renderer cannot read environment variables, open new windows or navigate away from the bundled UI; the Content-Security-Policy forbids `eval`

### Content Security

- Mermaid diagrams use `securityLevel: 'antiscript'` (`strict` behaves identically with the bundled Mermaid; `loose` is never used)
- HTML sanitization is performed on rendered content
- CSRF protection is enabled for all state-changing operations

## Reporting a Vulnerability

If you discover a security vulnerability, please [open a private security advisory](https://github.com/dimpletz/markdown-viewer/security/advisories/new).

Do **not** include sensitive details in a public issue.

We will respond within 48 hours and provide a timeline for a fix.

## Security Checklist for Deployment

- [ ] SECRET_KEY environment variable is set
- [ ] FLASK_ENV=production is set
- [ ] NODE_ENV=production is set
- [ ] HTTPS is configured for any web deployment
- [ ] File access is restricted to necessary directories
- [ ] Logs are monitored for suspicious activity
- [ ] Dependencies are up to date
- [ ] Electron is packaged with latest security patches

## Accepted Findings (2.0.0 review, 2026-12-09)

Reviewed against the shipped configuration. The shipped-JavaScript entries are machine-checked: `scripts/ci_baseline_compare.py` fails on any advisory not recorded, with affected and patched ranges, source, exposure analysis and mitigations, in `scripts/accepted_advisories.json`.

1. **KaTeX** `GHSA-238p-pmpm-9mq7` (low; affects `< 0.18.2`; also the KaTeX copy inside Mermaid)
- Exposure: needs existing prototype pollution plus KaTeX's `trust` option, which the application and Mermaid never enable.
- Mitigations: CSP without `eval` or inline script, navigation restrictions, DOMPurify on all rendered HTML.

2. **DOMPurify 3.4.12 bundled inside Mermaid** (7 advisories: `GHSA-55q2-fjhq-7xh7`, `GHSA-6688-9rhm-gjv2`, `GHSA-c6gr-qvv4-5v3f`, `GHSA-cg2g-xh64-v4q7`, `GHSA-hrxw-jjj6-2g2j`, `GHSA-mrv2-3pqr-j5jr`, `GHSA-qm7q-q8h9-jg8q`)
- Exposure: each requires `IN_PLACE`, `SAFE_FOR_TEMPLATES` or an XHTML parser setting. Mermaid enables none of them; a test asserts this against the shipped bundle. The application's own DOMPurify is 3.5.1.
- Resolution path: a Mermaid release that bundles a patched DOMPurify and KaTeX (Mermaid 12; deferred).

3. **Build-time `tar` 7.5.x (high) and other electron-builder dependencies (glob, minimatch, @electron/asar, rimraf, temp; moderate)**
- Exposure: used only while building the desktop package (extracting checksum-verified toolsets). They are not part of the packaged application.
- Mitigations: builds run from the locked dependency tree on clean CI runners; registry signatures are verified with `npm audit signatures`; the fix for `tar` needs a transitive major upgrade that was not forced.

4. **Combined test coverage 88% against the 90% target** is a documented release exception.

5. Source scan findings (`bandit`): `B310` (`urllib.request.urlopen`) in `markdown_viewer/exporters/word_exporter.py`
- Reason accepted: used for remote image retrieval; no high or critical findings.
- Mitigation: keep strict input validation on URL sources.

