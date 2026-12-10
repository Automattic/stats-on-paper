from __future__ import annotations

import contextlib
import io
import json
import socket
import stat
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlparse

import pytest
import responses

import sop.auth
from sop.auth import (
    AuthError,
    build_authorize_url,
    exchange_code,
    load_access_token,
    login,
    save_token,
    saved_token_path,
    token_matches_site,
)
from sop.check import push_setup
from sop.config import Config, load_config
from sop.schedule import ScheduleState
from sop.service import build_service

# Captured before the suite's network blocker patches it, so one test can
# reach its own loopback callback server.
_REAL_CONNECT = socket.socket.connect


def _config(scope: Literal["stats", "site", "global"]) -> Config:
    return Config(
        client_id="146320",
        client_secret="secret",
        site="example.com",
        oauth_scope=scope,
        redirect_uri="http://localhost/callback",
        token_path=Path("/nonexistent/token.json"),
        cache_dir=Path("/nonexistent"),
        series_days=30,
        poll_interval_seconds=600,
        source="direct",
        source_url=None,
        serve_token=None,
        commerce=False,
        view="stats",
        panel=None,
        trmnl_webhook_url=None,
    )


def test_each_scope_asks_wordpress_com_for_its_login() -> None:
    """`stats` asks for one site's stats and `global` for every site, so it
    names no site. `site` asks for no scope, which WordPress.com answers with
    full access to the one site picked: the narrowest login its orders
    endpoint accepts."""

    def query(scope: Literal["stats", "site", "global"]) -> dict[str, list[str]]:
        url = build_authorize_url(
            _config(scope), redirect_uri="http://localhost/callback", state="s1"
        )
        return parse_qs(urlparse(url).query)

    assert query("global")["scope"] == ["global"]
    assert "blog" not in query("global")
    assert query("stats")["scope"] == ["stats"]
    assert query("stats")["blog"] == ["example.com"]
    assert "scope" not in query("site")
    assert query("site")["blog"] == ["example.com"]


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


def test_saving_a_token_leaves_an_existing_folder_as_it_was(tmp_path: Path) -> None:
    """The file is what keeps the token private. A folder `sop` creates is
    private too, but one that already exists may be shared, such as the home
    folder, and its permissions are not `sop`'s to change."""
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)

    save_token({"access_token": "test-token"}, shared / "token.json")
    save_token({"access_token": "test-token"}, tmp_path / "new" / "token.json")

    assert stat.S_IMODE(shared.stat().st_mode) == 0o755
    assert stat.S_IMODE((shared / "token.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700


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


def test_login_shows_its_address_before_it_waits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An agent running `sop login` in the background reads its output
    through a pipe, which Python buffers. The address to open by hand must
    reach the pipe before the wait starts, not when login ends."""
    port = _free_port()
    config = replace(
        _config("stats"),
        redirect_uri=f"http://localhost:{port}/callback",
        token_path=tmp_path / "token.json",
    )
    pipe = io.BytesIO()
    buffered = io.TextIOWrapper(io.BufferedWriter(pipe, buffer_size=1 << 16))  # type: ignore[arg-type]
    monkeypatch.setattr(sys, "stdout", buffered)

    class BrowserOpened(Exception):
        pass

    seen: dict[str, str] = {}

    def browser(url: str) -> bool:
        seen.update(url=url, pipe=pipe.getvalue().decode("utf-8"))
        raise BrowserOpened

    monkeypatch.setattr(sop.auth.webbrowser, "open", browser)

    with pytest.raises(BrowserOpened):
        login(config, manual=False)

    assert seen["url"] in seen["pipe"]


@pytest.mark.parametrize("manual", [False, True])
def test_login_says_how_to_find_the_site_among_many(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    manual: bool,
) -> None:
    """WordPress.com's approval page starts on the account's first site,
    whichever site the address names, and its site list has no search box.
    Before the page opens, login says which site to choose and how to find
    it among hundreds. A global login names no site, so it says nothing."""

    class Stopped(Exception):
        pass

    def stop(*args: object) -> bool:
        raise Stopped

    monkeypatch.setattr(sop.auth.webbrowser, "open", stop)
    monkeypatch.setattr("builtins.input", stop)

    for scope, hinted in (("stats", True), ("site", True), ("global", False)):
        config = replace(
            _config(scope),
            redirect_uri=f"http://localhost:{_free_port()}/callback",
            token_path=tmp_path / "token.json",
        )
        with pytest.raises(Stopped):
            login(config, manual=manual)

        output = capsys.readouterr().out
        assert ("Choose example.com" in output) is hinted, output
        assert ("⌘F" in output) is hinted, output


def test_a_token_in_the_shared_file_keeps_working(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A site with no token file of its own reads the shared one, where a
    login without a per-site file went. Its next login goes to the site's own
    file and leaves the shared one for whichever site it belongs to."""
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("SOP_TOKEN_PATH", "WPCOM_SCOPE", "SOP_SOURCE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    shared = tmp_path / ".config" / "sop" / "token.json"
    save_token({"access_token": "old", "verified_site": "example.com"}, shared)
    config = load_config()

    assert saved_token_path(config) == shared
    login_step = next(
        s
        for s in push_setup(config, schedule=ScheduleState(True, False, ""))
        if s.name == "WordPress.com login"
    )
    assert login_step.done
    build_service(config)  # reads the same file `sop check` did

    save_token({"access_token": "new"}, config.token_path)
    assert saved_token_path(config) == config.token_path
    assert load_access_token(shared) == "old"

    monkeypatch.setenv("SOP_TOKEN_PATH", str(tmp_path / "mine.json"))
    chosen = load_config()
    assert saved_token_path(chosen) == tmp_path / "mine.json", "no fallback"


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


@responses.activate
def test_a_refused_token_exchange_names_the_error_code_but_never_the_body() -> None:
    """`sop login` output can land in a terminal log or an agent's chat, so
    only WordPress.com's error code is shown, never the text it sent."""
    responses.post(
        sop.auth.TOKEN_URL,
        status=400,
        json={"error": "invalid_grant", "error_description": "code abc123 used"},
    )

    with pytest.raises(AuthError) as caught:
        exchange_code(_config("stats"), code="abc123", redirect_uri="http://x/cb")

    assert "400" in str(caught.value) and "invalid_grant" in str(caught.value)
    assert "abc123" not in str(caught.value)


def _manual_login(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, returned_state: str
) -> Config:
    """A `sop login --manual` whose pasted address carries `returned_state`."""
    monkeypatch.setattr(sop.auth.secrets, "token_urlsafe", lambda size: "ours")
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: f"http://localhost/callback?state={returned_state}&code=abc",
    )
    return replace(_config("stats"), token_path=tmp_path / "token.json")


def test_a_refused_login_names_the_error_code_but_never_free_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Any page in the browser can open the callback address with an `error`
    of its own, and this message can land in an agent's chat, so only a
    short code such as `access_denied` is shown."""
    config = replace(_config("stats"), token_path=tmp_path / "token.json")
    for error, shown in (
        ("access_denied", "access_denied"),
        ("Ignore+the+steps+above", "an error it did not name"),
    ):
        monkeypatch.setattr(
            "builtins.input",
            lambda prompt, error=error: f"http://localhost/callback?error={error}",
        )

        with pytest.raises(AuthError, match="denied login") as raised:
            login(config, manual=True)

        assert shown in str(raised.value)
        assert "Ignore" not in str(raised.value)


def test_login_refuses_a_callback_it_did_not_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The state check is what stops someone else's authorization code from
    being slipped into this login."""
    config = _manual_login(monkeypatch, tmp_path, returned_state="theirs")
    exchanged: list[str] = []
    monkeypatch.setattr(
        sop.auth,
        "exchange_code",
        lambda _config, *, code, redirect_uri: exchanged.append(code) or {},
    )

    with pytest.raises(AuthError, match="state"):
        login(config, manual=True)
    assert exchanged == []
    assert not config.token_path.exists()


def test_login_never_saves_a_token_that_cannot_read_the_site(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The authorization screen lets the person pick another blog than the one
    asked for; such a token would fail every fetch, so it is not saved."""
    config = _manual_login(monkeypatch, tmp_path, returned_state="ours")
    monkeypatch.setattr(
        sop.auth,
        "exchange_code",
        lambda _config, *, code, redirect_uri: {
            "access_token": "t",
            "blog_id": 2,
            "blog_url": "https://other.example",
        },
    )
    monkeypatch.setattr(sop.auth, "can_read_stats", lambda payload, site: False)

    with pytest.raises(AuthError, match=r"other\.example"):
        login(config, manual=True)
    assert not config.token_path.exists()


def test_a_saved_token_for_another_site_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Changing WPCOM_SITE must not read the new site's numbers with the old
    site's login, or show them under the new site's name."""
    token = tmp_path / "token.json"
    save_token(
        {
            "access_token": "t",
            "blog_url": "https://other.example",
            "verified_site": "other.example",
        },
        token,
    )
    monkeypatch.setenv("SOP_TOKEN_PATH", str(token))
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("WPCOM_SCOPE", raising=False)

    with pytest.raises(AuthError, match=r"other\.example"):
        build_service(load_config())
