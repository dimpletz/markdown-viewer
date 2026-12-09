"""Behavioural regression tests for the vendored Mermaid and Axios bundles in real Chromium."""

# pylint: disable=redefined-outer-name

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

RENDERER = Path(__file__).resolve().parents[1] / "markdown_viewer" / "electron" / "renderer"
MERMAID = RENDERER / "vendor" / "mermaid" / "mermaid.min.js"
AXIOS = RENDERER / "vendor" / "axios" / "axios.min.js"

DIAGRAMS = {
    "flowchart": 'flowchart TD\n A["Line1<br/>Line2 日本"] --> B{Ok?}\n B -->|yes| C[Done]',
    "sequence": "sequenceDiagram\n Alice->>Bob: Hi\n Bob-->>Alice: Hello",
    "class": "classDiagram\n Animal <|-- Dog\n Animal : +int age",
    "state": "stateDiagram-v2\n [*] --> Still\n Still --> [*]",
    "er": "erDiagram\n CUSTOMER ||--o{ ORDER : places",
    "gantt": "gantt\n title T\n section S\n A :a1, 2024-01-01, 3d",
    "pie": 'pie title P\n "a" : 3\n "b" : 5',
    "mindmap": "mindmap\n root((r))\n  a\n  b",
    "gitgraph": "gitGraph\n commit\n branch x\n commit",
}

HOSTILE_DIAGRAMS = {
    "inline-handler": 'flowchart TD\n A["<img src=x onerror=window.__pwn=1>"] --> B',
    "click-callback": "flowchart TD\n A --> B\n click A call window.__pwn=2()",
    "click-javascript-href": 'flowchart TD\n A --> B\n click B href "javascript:window.__pwn=3"',
    "script-label": 'flowchart TD\n A["<script>window.__pwn=4</script>"] --> B',
    "svg-onload": 'flowchart TD\n A["<svg onload=window.__pwn=5>"] --> B',
}

RENDER = """async ([id, source]) => {
  const result = await mermaid.render(id, source);
  const host = document.createElement('div');
  host.innerHTML = result.svg;
  return {
    svg: host.querySelector('svg') !== null,
    text: host.textContent,
    scripts: host.querySelectorAll('script').length,
    handlers: Array.from(host.querySelectorAll('*')).filter(
      (el) => Array.from(el.attributes).some((a) => a.name.toLowerCase().startsWith('on'))
    ).length,
    jsHref: /(?:href|xlink:href)=["']\\s*javascript:/i.test(result.svg),
    pwn: window.__pwn || 0,
  };
}"""


def configured_security_level():
    source = (RENDERER / "scripts" / "renderer.js").read_text(encoding="utf-8")
    return re.search(r"securityLevel:\s*\"(\w+)\"", source).group(1)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except PlaywrightError as exc:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"Chromium is not installed: {str(exc).splitlines()[0]}")
        yield instance
        instance.close()


def app_csp():
    """The Content-Security-Policy the desktop app really ships (meta tag of index.html)."""
    html = (RENDERER / "index.html").read_text(encoding="utf-8")
    return " ".join(
        re.search(r'Content-Security-Policy"\s+content="([^"]+)"', html).group(1).split()
    )


@pytest.fixture()
def mermaid_page(browser):
    """Mermaid served from a page that enforces the application's own CSP."""
    tab = browser.new_page()
    csp = app_csp()
    page_html = '<!doctype html><html><body><script src="/mermaid.min.js"></script><script src="/probe.js"></script></body></html>'
    tab.route(
        "http://app.test/",
        lambda r: r.fulfill(
            status=200,
            content_type="text/html",
            headers={"Content-Security-Policy": csp},
            body=page_html,
        ),
    )
    tab.route(
        "http://app.test/mermaid.min.js",
        lambda r: r.fulfill(status=200, content_type="text/javascript", path=str(MERMAID)),
    )
    tab.route(
        "http://app.test/probe.js",
        lambda r: r.fulfill(
            status=200,
            content_type="text/javascript",
            body="try { eval('1'); window.__evalProbe = 'allowed'; } catch (e) { window.__evalProbe = e.name; }",
        ),
    )
    tab.goto("http://app.test/")
    tab.evaluate(
        "(level) => { window.__pwn = 0; window.alert = () => { window.__pwn = 99; };"
        " mermaid.initialize({startOnLoad: false, securityLevel: level, theme: 'default'}); }",
        configured_security_level(),
    )
    yield tab
    tab.close()


def test_application_csp_forbids_eval():
    csp = app_csp()
    assert "'unsafe-eval'" not in csp
    assert "script-src 'self';" in csp


def test_csp_really_blocks_eval_in_the_test_page(mermaid_page):
    assert mermaid_page.evaluate("() => window.__evalProbe") == "EvalError"


@pytest.fixture()
def axios_page(browser):
    tab = browser.new_page()
    tab.set_content("<!doctype html><html><body></body></html>")
    tab.add_script_tag(path=str(AXIOS))
    yield tab
    tab.close()


def test_renderer_never_uses_the_loose_mermaid_security_level():
    assert configured_security_level() in {"strict", "antiscript", "sandbox"}


@pytest.mark.parametrize("name", sorted(DIAGRAMS))
def test_supported_diagram_types_render(mermaid_page, name):
    result = mermaid_page.evaluate(RENDER, [f"d-{name}", DIAGRAMS[name]])
    assert result["svg"] and result["scripts"] == 0 and result["handlers"] == 0


def test_html_line_breaks_and_unicode_survive(mermaid_page):
    text = mermaid_page.evaluate(RENDER, ["d-br", DIAGRAMS["flowchart"]])["text"]
    assert "Line1" in text and "Line2" in text and "日本" in text


@pytest.mark.parametrize("name", sorted(HOSTILE_DIAGRAMS))
def test_hostile_diagrams_do_not_execute_script(mermaid_page, name):
    result = mermaid_page.evaluate(RENDER, [f"h-{name}", HOSTILE_DIAGRAMS[name]])
    assert result["pwn"] == 0
    assert result["scripts"] == 0
    assert result["handlers"] == 0
    assert result["jsHref"] is False


def test_invalid_diagram_is_a_rejected_promise_not_a_crash(mermaid_page):
    with pytest.raises(PlaywrightError, match="Parse error"):
        mermaid_page.evaluate(RENDER, ["bad", "flowchart TD\n A -->"])


def test_axios_sends_json_body_and_csrf_header_with_credentials(axios_page):
    captured = {}

    def fulfil(route):
        request = route.request
        captured["headers"] = request.headers
        captured["body"] = request.post_data
        route.fulfill(
            status=200,
            content_type="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
            body='{"success": true, "html": "<p>ok</p>"}',
        )

    axios_page.route("http://backend.invalid/api/render", fulfil)
    data = axios_page.evaluate("""async () => {
          axios.defaults.headers.common['X-CSRFToken'] = 'token-123';
          const r = await axios.post('http://backend.invalid/api/render',
            {content: '# hi', options: {basePath: 'C:\\\\docs'}});
          return r.data;
        }""")
    assert data == {"success": True, "html": "<p>ok</p>"}
    assert captured["headers"]["x-csrftoken"] == "token-123"
    assert captured["headers"]["content-type"].startswith("application/json")
    assert '"content":"# hi"' in captured["body"]


def test_axios_rejects_http_errors_with_the_response_attached(axios_page):
    axios_page.route(
        "http://backend.invalid/api/render",
        lambda route: route.fulfill(
            status=400,
            content_type="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
            body='{"success": false}',
        ),
    )
    status = axios_page.evaluate("""() => axios.post('http://backend.invalid/api/render', {})
              .then(() => null, (e) => e.response.status)""")
    assert status == 400
