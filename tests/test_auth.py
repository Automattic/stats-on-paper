from __future__ import annotations

import contextlib
import json
import socket
import stat
import threading
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

import sop.auth
from sop.auth import (
    AuthError,
    build_authorize_url,
    load_access_token,
    login,
    save_token,
    token_matches_site,
)
from sop.config import Config

# Captured before the suite's network blocker patches it, so one test can
# reach its own loopback callback server.
_REAL_CONNECT = socket.socket.connect


def _config(scope: str) -> Config:
    return Config(
        client_id="146320",
        client_secret="secret",
        site="example.com",
        oauth_scope="global" if scope == "global" else "stats",
        redirect_uri="http://localhost/callback",
        token_path=Path("/nonexistent/token.json"),
        cache_dir=Path("/nonexistent"),
        series_days=30,
        poll_interval_seconds=600,
        timezone="Europe/Madrid",
        source="direct",
        source_url=None,
        serve_token=None,
        commerce=False,
        view="stats",
        panel=None,
        trmnl_webhook_url=None,
    )


def test_global_scope_authorize_url_omits_blog() -> None:
    url = build_authorize_url(
        _config("global"), redirect_uri="http://localhost/callback", state="s1"
    )
    assert "scope=global" in url
    assert "blog=" not in url

    single = build_authorize_url(
        _config("stats"), redirect_uri="http://localhost/callback", state="s1"
    )
    assert "scope=stats" in single
    assert "blog=example.com" in single


def test_token_file_is_private(tmp_path: object) -> None:
    path = tmp_path / "config" / "token.json"
    save_token(
        {
            "access_token": "test-token",
            "token_type": "bearer",
            "unexpected": "not stored",
        },
        path,
    )

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    payload = json.loads(path.read_text())
    assert payload == {
        "access_token": "test-token",
        "token_type": "bearer",
    }
    assert load_access_token(path) == "test-token"


def test_token_matches_site_by_domain_or_id_only() -> None:
    payload = {"blog_id": "9288856", "blog_url": "https://granted.example.com"}

    assert token_matches_site(payload, "granted.example.com")
    assert token_matches_site(payload, "9288856")
    assert not token_matches_site(payload, "requested.example.com")


def _loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a test reach its own local server, and still nothing else."""
    blocked = socket.socket.connect

    def connect(self: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host in {"127.0.0.1", "::1", "localhost"}:
            return _REAL_CONNECT(self, address)
        return blocked(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_login_finishes_on_its_own_at_the_registered_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """After the person approves in the browser, WordPress.com sends them to
    the address registered for the app, and `sop login` takes it from there:
    nothing to copy and paste, which also lets an AI agent run it. A stray
    request first, such as a browser fetching its icon, must not end the wait."""
    _loopback_only(monkeypatch)
    port = _free_port()
    config = replace(
        _config("stats"),
        redirect_uri=f"http://localhost:{port}/callback",
        token_path=tmp_path / "token.json",
    )
    exchanged: dict[str, str] = {}

    def fake_exchange(_: Config, *, code: str, redirect_uri: str) -> dict[str, object]:
        exchanged.update(code=code, redirect_uri=redirect_uri)
        return {"access_token": "t", "blog_id": 1, "blog_url": "https://example.com"}

    def approving_browser(url: str) -> bool:
        state = parse_qs(urlparse(url).query)["state"][0]

        def approve() -> None:
            for path in ("/favicon.ico", f"/callback?state={state}&code=abc"):
                with contextlib.suppress(urllib.error.HTTPError):
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5)

        threading.Thread(target=approve, daemon=True).start()
        return True

    monkeypatch.setattr(sop.auth, "exchange_code", fake_exchange)
    monkeypatch.setattr(sop.auth.webbrowser, "open", approving_browser)
    # A regression must fail in seconds, not wait the real five minutes.
    monkeypatch.setattr(sop.auth, "CALLBACK_WAIT_SECONDS", 10)

    assert login(config, manual=False) == config.token_path
    assert exchanged == {
        "code": "abc",
        "redirect_uri": f"http://localhost:{port}/callback",
    }
    assert load_access_token(config.token_path) == "t"


def test_login_explains_an_address_it_cannot_listen_on() -> None:
    for redirect_uri in (
        "http://localhost/callback",
        "https://example.com/callback",
    ):
        config = replace(_config("stats"), redirect_uri=redirect_uri)

        with pytest.raises(AuthError) as caught:
            login(config, manual=False)

        assert "WPCOM_REDIRECT_URI" in str(caught.value)
        assert "--manual" in str(caught.value)
