"""Desktop (Electron) authentication: per-launch token alongside the unchanged CSRF protection."""

# pylint: disable=redefined-outer-name

import inspect
import logging

import pytest
from flask_wtf.csrf import CSRFError, CSRFProtect

from markdown_viewer.app import create_app
from markdown_viewer.desktop_auth import (
    DESKTOP_ENV_VAR,
    DESKTOP_HEADER,
    MIN_TOKEN_LENGTH,
    generate_desktop_token,
    token_from_environment,
)

TOKEN = generate_desktop_token()
DOCUMENT = {"content": "# Café 日本\n\nH~2~O and x^2^\n", "options": {}}


@pytest.fixture()
def desktop_client():
    app = create_app({"TESTING": True, "DESKTOP_TOKEN": TOKEN})
    return app.test_client()


@pytest.fixture()
def browser_client():
    """An app with no desktop token configured: ordinary browser mode."""
    app = create_app({"TESTING": True, "DESKTOP_TOKEN": None})
    return app.test_client()


def post_render(client, headers=None):
    return client.post("/api/render", json=DOCUMENT, headers=headers or {})


def test_desktop_request_with_valid_token_is_authenticated_without_csrf(desktop_client):
    response = post_render(desktop_client, {DESKTOP_HEADER: TOKEN, "Origin": "null"})
    assert response.status_code == 200
    html = response.get_json()["html"]
    assert "<sub>2</sub>" in html and "<sup>2</sup>" in html  # the server-side pipeline ran
    assert "Café 日本" in html


def test_desktop_request_without_token_is_rejected(desktop_client):
    response = post_render(desktop_client)
    assert response.status_code == 400
    assert "CSRF" in response.get_json()["error"]["message"]


@pytest.mark.parametrize("bad", ["", "wrong", TOKEN[:-1], TOKEN + "x", TOKEN.upper(), "é" * 40])
def test_desktop_request_with_invalid_token_is_rejected(desktop_client, bad):
    response = post_render(desktop_client, {DESKTOP_HEADER: bad})
    assert response.status_code == 403


def test_invalid_token_is_not_downgraded_to_a_valid_csrf_check(desktop_client):
    csrf = desktop_client.get("/api/csrf").get_json()["csrf_token"]
    response = post_render(desktop_client, {"X-CSRFToken": csrf, DESKTOP_HEADER: "wrong"})
    assert response.status_code == 403


def test_token_header_is_refused_when_desktop_mode_is_not_enabled(browser_client):
    for value in ("", "anything", TOKEN):
        assert post_render(browser_client, {DESKTOP_HEADER: value}).status_code == 403


def test_browser_mode_csrf_still_works_for_a_same_origin_page(browser_client):
    token = browser_client.get("/api/csrf").get_json()["csrf_token"]
    response = post_render(browser_client, {"X-CSRFToken": token})
    assert response.status_code == 200


def test_browser_mode_rejects_missing_and_forged_csrf_tokens(browser_client):
    assert post_render(browser_client).status_code == 400
    assert post_render(browser_client, {"X-CSRFToken": "forged"}).status_code == 400


def test_desktop_mode_does_not_weaken_browser_csrf(desktop_client):
    token = desktop_client.get("/api/csrf").get_json()["csrf_token"]
    assert post_render(desktop_client, {"X-CSRFToken": token}).status_code == 200
    assert post_render(desktop_client, {"X-CSRFToken": "forged"}).status_code == 400


def test_cross_origin_request_without_token_is_rejected_and_not_readable(desktop_client):
    response = post_render(desktop_client, {"Origin": "http://evil.example"})
    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers


def test_cross_origin_preflight_is_not_granted_to_foreign_or_null_origins(desktop_client):
    for origin in ("http://evil.example", "null", "file://"):
        preflight = desktop_client.options(
            "/api/render",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert "Access-Control-Allow-Origin" not in preflight.headers


def test_token_never_appears_in_responses_or_logs(desktop_client, caplog):
    with caplog.at_level(logging.DEBUG):
        accepted = post_render(desktop_client, {DESKTOP_HEADER: TOKEN})
        rejected = post_render(desktop_client, {DESKTOP_HEADER: TOKEN + "x"})
    for response in (accepted, rejected):
        assert TOKEN not in response.get_data(as_text=True)
        assert TOKEN not in str(dict(response.headers))
    assert TOKEN not in caplog.text


def test_token_is_only_read_from_the_environment_when_long_enough(monkeypatch):
    monkeypatch.delenv(DESKTOP_ENV_VAR, raising=False)
    assert token_from_environment() is None
    monkeypatch.setenv(DESKTOP_ENV_VAR, "x" * (MIN_TOKEN_LENGTH - 1))
    assert token_from_environment() is None
    monkeypatch.setenv(DESKTOP_ENV_VAR, TOKEN)
    assert token_from_environment() == TOKEN


def test_app_picks_up_the_token_from_the_environment(monkeypatch):
    monkeypatch.setenv(DESKTOP_ENV_VAR, TOKEN)
    client = create_app({"TESTING": True}).test_client()
    assert post_render(client, {DESKTOP_HEADER: TOKEN}).status_code == 200


def test_generated_tokens_are_long_and_unique():
    tokens = {generate_desktop_token() for _ in range(50)}
    assert len(tokens) == 50
    assert all(len(token) >= MIN_TOKEN_LENGTH for token in tokens)


def test_protect_works_with_both_flask_wtf_call_styles():
    """Flask-WTF 1.3 calls protect(apply_exemptions=True); older releases call protect()."""
    app = create_app({"TESTING": True, "DESKTOP_TOKEN": TOKEN})
    csrf = app.extensions["csrf"]
    styles = [{}]
    if "apply_exemptions" in inspect.signature(CSRFProtect.protect).parameters:
        styles.append({"apply_exemptions": True})
    for kwargs in styles:
        with app.test_request_context(
            "/api/render", method="POST", headers={DESKTOP_HEADER: TOKEN}
        ):
            csrf.protect(**kwargs)
        with app.test_request_context("/api/render", method="POST"):
            with pytest.raises(CSRFError):
                csrf.protect(**kwargs)


def test_token_header_on_a_safe_method_is_ignored(desktop_client):
    assert desktop_client.get("/api/health", headers={DESKTOP_HEADER: "wrong"}).status_code == 200
