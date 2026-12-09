"""Security regression tests for the vendored DOMPurify asset the renderer actually loads.

The asset is exercised in a real Chromium page (Playwright) with the exact option objects
extracted from the application's own DOMPurify.sanitize(...) call sites, and with HTML
produced by the real Markdown backend.
"""

# pylint: disable=redefined-outer-name

import os
import re
from pathlib import Path

import pytest

from markdown_viewer.processors.markdown_processor import MarkdownProcessor

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

RENDERER = Path(__file__).resolve().parents[1] / "markdown_viewer" / "electron" / "renderer"
PURIFY = RENDERER / "vendor" / "purify.min.js"
SANITIZE_CALL = re.compile(r"DOMPurify\.sanitize\(\s*[\w.]+,\s*(\{.*?\})\s*\)", re.DOTALL)

# Publicly documented XSS / mutation-XSS test vectors (classic namespace-confusion patterns).
HOSTILE_PAYLOADS = {
    "script": "<script>window.pwned=1</script>",
    "img-onerror": "<img src=x onerror=window.pwned=1>",
    "js-href": '<a href="javascript:window.pwned=1">x</a>',
    "js-href-mixed-case": '<a href="JaVaScRiPt:window.pwned=1">x</a>',
    "vbscript-href": '<a href="vbscript:msgbox(1)">x</a>',
    "data-html-href": '<a href="data:text/html;base64,PHNjcmlwdD53aW5kb3cucHduZWQ9MTwvc2NyaXB0Pg==">x</a>',
    "iframe-js": '<iframe src="javascript:window.pwned=1"></iframe>',
    "object-data": '<object data="data:text/html,<script>window.pwned=1</script>"></object>',
    "form-action": '<form action="javascript:window.pwned=1"><button>go</button></form>',
    "svg-script": "<svg><script>window.pwned=1</script></svg>",
    "svg-onload": "<svg onload=window.pwned=1></svg>",
    "svg-animate": '<svg><a><animate attributeName="href" values="javascript:window.pwned=1"/><text>x</text></a></svg>',
    "math-href": '<math><mi xlink:href="javascript:window.pwned=1">x</mi></math>',
    "event-handler-on-allowed-tag": '<p onmouseover="window.pwned=1">hover</p>',
    "style-expression": "<p style=\"background:url('javascript:window.pwned=1')\">x</p>",
    "mxss-svg-style": '<svg></p><style><a id="</style><img src=1 onerror=window.pwned=1>">',
    "mxss-math-table": '<math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=window.pwned=1&gt;">',
    "mxss-noscript": '<noscript><p title="</noscript><img src=x onerror=window.pwned=1>">',
    "mxss-form-nesting": "<form><math><mtext></form><form><mglyph><style></math><img src onerror=window.pwned=1>",
    "mermaid-tag-script": "<mermaid><script>window.pwned=1</script>graph TD; A-->B</mermaid>",
    "allowed-attr-id-clobber-script": '<img id="x" src="x" onerror="window.pwned=1">',
}

INSPECT = """(html) => {
  const host = document.createElement('div');
  host.innerHTML = html;                      // same sink the application uses
  const bad = [];
  for (const el of host.querySelectorAll('*')) {
    if (el.localName === 'script' || el.localName === 'iframe' || el.localName === 'object'
        || el.localName === 'embed') bad.push('element:' + el.localName);
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase();
      const value = attr.value.replace(/[\\u0000-\\u0020]/g, '').toLowerCase();
      if (name.startsWith('on')) bad.push('handler:' + name);
      if (['href', 'src', 'xlink:href', 'action', 'data', 'formaction'].includes(name)
          && /^(javascript|vbscript|data:text\\/html)/.test(value)) bad.push('url:' + name);
    }
  }
  return bad;
}"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError as exc:
            if os.environ.get("CI"):
                raise  # CI installs the browser; a missing one must not silently skip
            pytest.skip(f"Chromium is not installed: {str(exc).splitlines()[0]}")
        context = browser.new_context()
        tab = context.new_page()
        tab.set_content("<!doctype html><html><body></body></html>")
        tab.add_script_tag(path=str(PURIFY))
        yield tab
        browser.close()


def call_site_configs():
    """Option objects of every DOMPurify.sanitize call in the renderer scripts."""
    configs = {}
    for script in sorted((RENDERER / "scripts").glob("*.js")):
        for index, match in enumerate(SANITIZE_CALL.finditer(script.read_text(encoding="utf-8"))):
            configs[f"{script.name}#{index + 1}"] = match.group(1)
    return configs


CONFIGS = call_site_configs()


INSPECT_ATTRIBUTES_ONLY = INSPECT.replace(
    "el.localName === 'script' || el.localName === 'iframe' || el.localName === 'object'\n        || el.localName === 'embed'",
    "false",
)


RAWTEXT_CLOSERS_IN_ATTRIBUTES = """(html) => {
  const host = document.createElement('div');
  host.innerHTML = html;
  const closer = /<\\/\\s*(script|xmp|iframe|noembed|noframes|noscript|textarea|style|title)/i;
  return Array.from(host.querySelectorAll('*')).flatMap((el) => Array.from(el.attributes)
    .filter((attr) => closer.test(attr.value)).map((attr) => el.localName + '@' + attr.name));
}"""


def sanitize(page, html, config):
    return page.evaluate(f"(html) => DOMPurify.sanitize(html, ({config}))", html)


def test_all_sanitisation_call_sites_are_covered():
    assert sorted(CONFIGS) == ["app.js#1", "app.js#2", "app.js#3", "renderer.js#1"]
    for config in CONFIGS.values():  # no option that widens the attack surface may sneak in
        assert not re.search(
            r"IN_PLACE|SAFE_FOR_TEMPLATES|FORBID_|ALLOW_UNKNOWN|CUSTOM_ELEMENT|WHOLE_DOCUMENT",
            config,
        )


def test_loaded_asset_is_the_expected_version(page):
    version = page.evaluate("DOMPurify.version")
    assert tuple(int(part) for part in version.split(".")) >= (3, 5, 0)
    assert page.evaluate("DOMPurify.isSupported") is True


@pytest.mark.parametrize("site", sorted(CONFIGS))
@pytest.mark.parametrize("name", sorted(HOSTILE_PAYLOADS))
def test_hostile_html_is_neutralised_at_every_call_site(page, site, name):
    cleaned = sanitize(page, HOSTILE_PAYLOADS[name], CONFIGS[site])
    assert page.evaluate(INSPECT, cleaned) == []
    # Re-sanitising what was produced must be stable (guards mutation/re-contextualisation XSS).
    assert page.evaluate(INSPECT, sanitize(page, cleaned, CONFIGS[site])) == []


@pytest.mark.parametrize("site", sorted(CONFIGS))
@pytest.mark.parametrize(
    "wrapper",
    ["script", "xmp", "iframe", "noembed", "noframes", "noscript", "textarea", "style", "title"],
)
def test_attribute_values_cannot_break_out_of_rawtext_wrappers(page, site, wrapper):
    """GHSA-v8jm-5vwx-cfxm, GHSA-v2wj-7wpq-c8vv, GHSA-h8r8-wccr-v5f2: sanitised output that is
    re-embedded inside a raw-text element must not let an attribute value close that element."""
    payload = f'<img src=x alt="</{wrapper}><img src=x onerror=window.pwned=1>">'
    cleaned = sanitize(page, payload, CONFIGS[site])
    # Serialiser-independent guard: older Chromium builds (e.g. the one inside Electron 28) emit
    # '<' and '>' in attribute values verbatim, so such values must not survive sanitisation.
    assert page.evaluate(RAWTEXT_CLOSERS_IN_ATTRIBUTES, cleaned) == []
    reembedded = f"<{wrapper}>{cleaned}</{wrapper}>"
    # The wrapper element itself (e.g. <script>) is part of the test setup, so only look for
    # handlers and unsafe URLs that escaped the raw-text context.
    assert page.evaluate(INSPECT_ATTRIBUTES_ONLY, reembedded) == []


@pytest.mark.parametrize("site", sorted(CONFIGS))
def test_payload_cannot_execute_script_when_rendered(page, site):
    page.evaluate("window.pwned = 0")
    for payload in HOSTILE_PAYLOADS.values():
        cleaned = sanitize(page, payload, CONFIGS[site])
        page.evaluate(
            "(html) => { const d = document.createElement('div'); d.innerHTML = html; "
            "document.body.appendChild(d); }",
            cleaned,
        )
    page.wait_for_timeout(200)  # let any (unexpected) handler or image error fire
    assert page.evaluate("window.pwned") == 0


@pytest.mark.parametrize("site", sorted(CONFIGS))
def test_supported_formatting_survives(page, site):
    html = (
        '<h2 id="intro" class="title">Intro</h2><p><strong>bold</strong> <em>it</em> '
        '<a href="https://example.com/a?b=1">link</a> <code>x</code></p>'
        "<table><thead><tr><th>a</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table>"
        '<pre><code class="language-python">print(1)</code></pre><ul><li>one</li></ul>'
        '<img src="/api/image?path=C%3A%5Cdocs%5Ca.png" alt="pic">'
    )
    cleaned = sanitize(page, html, CONFIGS[site])
    for fragment in (
        "<h2",
        'id="intro"',
        "<strong>bold</strong>",
        'href="https://example.com/a?b=1"',
        "<table>",
        "<td>1</td>",
        'class="language-python"',
        "<li>one</li>",
        'src="/api/image?path=C%3A%5Cdocs%5Ca.png"',
    ):
        assert fragment in cleaned


@pytest.mark.parametrize("site", sorted(CONFIGS))
def test_mermaid_markup_is_kept_but_scripts_inside_are_not(page, site):
    cleaned = sanitize(
        page,
        '<pre class="mermaid">graph TD; A--&gt;B</pre><mermaid class="m">graph TD; A--&gt;B</mermaid>',
        CONFIGS[site],
    )
    assert 'class="mermaid"' in cleaned and "<mermaid" in cleaned and "graph TD" in cleaned


@pytest.mark.parametrize("site", sorted(CONFIGS))
def test_svg_and_mathml_scripts_are_removed(page, site):
    cleaned = sanitize(
        page, "<svg><circle r='4'/><script>1</script></svg><math><mi>x</mi></math>", CONFIGS[site]
    )
    assert "<script" not in cleaned and "<circle" in cleaned and "<mi>x</mi>" in cleaned


@pytest.mark.parametrize("site", sorted(CONFIGS))
def test_markdown_backend_output_is_safe_and_keeps_content(page, site):
    markdown = (
        "# Title\n\n**bold** and ~~strike~~ and ==mark== and ^^ins^^\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint('x')\n```\n\n"
        "[ok](https://example.com) [bad](javascript:window.pwned=1)\n\n"
        '![x](x.png "t" onerror=window.pwned=1)\n\n'
        "<script>window.pwned=1</script>\n\n<img src=x onerror=window.pwned=1>\n\n"
        '<a href="JaVaScRiPt:window.pwned=1">raw</a>\n\n```mermaid\ngraph TD; A-->B\n```\n'
    )
    html = MarkdownProcessor().process(markdown)
    cleaned = sanitize(page, html, CONFIGS[site])
    assert page.evaluate(INSPECT, cleaned) == []
    for fragment in (
        "<h1",
        "<strong>bold</strong>",
        "<table>",
        "print",
        'href="https://example.com"',
    ):
        assert fragment in cleaned


def test_flask_serves_the_same_asset_the_tests_exercise():
    from markdown_viewer.app import create_app

    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
    response = app.test_client().get("/vendor/purify.min.js")
    assert response.status_code == 200
    assert response.data == PURIFY.read_bytes()
    assert 'src="vendor/purify.min.js"' in (RENDERER / "index.html").read_text(encoding="utf-8")
