"""WordPress.com OAuth login and token storage."""

from __future__ import annotations

import errno
import json
import secrets
import select
import socket
import time
import webbrowser
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from sop.client import error_code, short_code
from sop.config import Config, ConfigError, app_refusal
from sop.files import write_private_json

AUTHORIZE_URL = "https://public-api.wordpress.com/oauth2/authorize"
TOKEN_URL = "https://public-api.wordpress.com/oauth2/token"
STATS_PROBE_URL = (
    "https://public-api.wordpress.com/rest/v1.1/sites/{site}/stats/summary"
)
# How long `sop login` waits for the person to approve in the browser.
CALLBACK_WAIT_SECONDS = 300


class AuthError(RuntimeError):
    """Login or token storage failed."""


def load_token_payload(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise AuthError(f"No token found at {path}. Run `sop login` first.") from error
    except (OSError, json.JSONDecodeError) as error:
        raise AuthError(f"Could not read token file {path}: {error}") from error
    if not isinstance(payload, dict):
        raise AuthError(f"Token file {path} is not a JSON object.")
    return payload


def load_access_token(path: Path) -> str:
    payload = load_token_payload(path)
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise AuthError(f"Token file {path} does not contain an access_token.")
    return token


def save_token(payload: Mapping[str, Any], path: Path) -> None:
    """Write the token file, readable only by its owner."""

    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise AuthError("WordPress.com token response did not contain access_token.")

    allowed = {
        "access_token",
        "blog_id",
        "blog_url",
        "expires_in",
        "refresh_token",
        "scope",
        "token_type",
        "verified_site",
    }
    safe_payload = {key: payload[key] for key in allowed if key in payload}

    # An existing folder, such as the home folder, keeps its permissions: the
    # file's own 0600 protects the token.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private_json(path, safe_payload, sort_keys=True)


def token_matches_site(payload: Mapping[str, Any], site: str) -> bool:
    """Whether a token grants the site.

    The approval page lets the person pick another site than the one asked
    for, and the token names the one granted. A mapped custom domain hides
    the right site behind its wordpress.com address; `sop login` then asks
    the API and records the answer as `verified_site`.
    """

    if payload.get("verified_site") == site:
        return True
    expected = site.strip().lower()
    if expected.isdigit() and str(payload.get("blog_id")) == expected:
        return True
    url = payload.get("blog_url")
    if isinstance(url, str):
        host = urlparse(url).hostname
        if host and host.lower() == expected:
            return True
    return False


def granted_blog(payload: Mapping[str, Any]) -> str:
    """The site a token was granted for, for error messages."""

    blog = payload.get("blog_url") or payload.get("blog_id")
    return str(blog) if blog else "an unknown blog"


def build_authorize_url(config: Config, *, redirect_uri: str, state: str) -> str:
    """Build the authorization URL for one site.

    `stats` asks for that site's stats alone. `site` asks for no scope, which
    WordPress.com answers with full access to the site: its orders endpoint
    refuses a stats token.
    """

    query: dict[str, str] = {
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    }
    if config.oauth_scope == "stats":
        query["scope"] = "stats"
    if not config.site:
        raise AuthError("OAuth login requires WPCOM_SITE.")
    query["blog"] = config.site
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def can_read_stats(payload: Mapping[str, Any], site: str) -> bool:
    """Ask WordPress.com whether a token can read a site's stats: the API
    resolves mapped domains that `token_matches_site` cannot."""

    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        return False
    try:
        response = requests.get(
            STATS_PROBE_URL.format(site=quote(site, safe="")),
            params={"period": "day", "num": "1"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
    except requests.RequestException as error:
        raise AuthError(f"Could not verify stats access for {site}: {error}") from error
    return response.status_code == 200


def exchange_code(config: Config, *, code: str, redirect_uri: str) -> dict[str, Any]:
    """Exchange an authorization code for a token."""

    data = {
        "client_id": config.client_id,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    # A Web app needs its secret. A Native app, such as the shared one, has
    # none: WordPress.com asks it for no secret.
    if config.client_secret:
        data["client_secret"] = config.client_secret
    try:
        response = requests.post(TOKEN_URL, data=data, timeout=30)
        response.raise_for_status()
    except requests.RequestException as error:
        # Only WordPress.com's error code is shown: the body is free text, and
        # this message can land in a terminal log or an agent's chat.
        detail = ""
        if error.response is not None:
            reason = error_code(error.response)
            status = error.response.status_code
            detail = f" ({status} {reason})" if reason else f" ({status})"
        raise AuthError(f"Token exchange failed{detail}") from error

    payload = response.json()
    if not isinstance(payload, dict):
        raise AuthError("WordPress.com returned a non-object token response.")
    return payload


def _wait_for_callback(servers: Sequence[_CallbackServer]) -> str:
    """Serve requests until WordPress.com's redirect arrives or time runs out."""

    deadline = time.monotonic() + CALLBACK_WAIT_SECONDS
    while True:
        for server in servers:
            if server.redirect_url is not None:
                return server.redirect_url
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AuthError(
                "Timed out waiting for approval in the browser. Run `sop login` again."
            )
        ready, _, _ = select.select(servers, [], [], remaining)
        for server in ready:
            server.timeout = remaining
            server.handle_request()
            if server.redirect_url is not None:
                break


def _code_from_redirect(redirect_url: str, expected_state: str) -> str:
    query = parse_qs(urlparse(redirect_url.strip()).query)
    if "error" in query:
        # Any page in the browser can open this address with an error of its
        # own, and this message can land in an agent's chat.
        reason = short_code(query["error"][0]) or "an error it did not name"
        raise AuthError(f"WordPress.com denied login: {reason}")
    state = query.get("state", [None])[0]
    if state != expected_state:
        raise AuthError("OAuth state did not match; refusing the callback.")
    code = query.get("code", [None])[0]
    if not code:
        raise AuthError("The pasted redirect URL does not contain an OAuth code.")
    return code


def _callback_address(redirect_uri: str) -> tuple[str, int, str]:
    """The host, port, and path `sop login` listens on: the registered URL's.

    WordPress.com sends the browser back to exactly the redirect URL the app
    registered, so the listener must sit there, on a port a normal user can
    open.
    """

    parsed = urlparse(redirect_uri)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1"}
        or parsed.port is None
    ):
        raise AuthError(
            "`sop login` waits for WordPress.com at the address in "
            "WPCOM_REDIRECT_URI, so it must be a local address with a port, such "
            "as http://localhost:7670/callback. Register that URL in your "
            "WordPress.com app and set WPCOM_REDIRECT_URI to it, or run "
            "`sop login --manual` to paste the address instead."
        )
    return parsed.hostname, parsed.port, parsed.path or "/"


class _CallbackServer(HTTPServer):
    redirect_url: str | None = None
    callback_path = "/callback"
    expected_state = ""


class _IPv6CallbackServer(_CallbackServer):
    address_family = socket.AF_INET6


def _callback_servers(host: str, port: int) -> list[_CallbackServer]:
    """Listen at every address the browser may bring WordPress.com's answer to.

    With no secret and no PKCE, whoever receives the answer can trade its code
    for a token, so no other program may hold either. Browsers try ::1 before
    127.0.0.1; a computer without IPv6 has no ::1 for anyone to take.
    """

    servers = [_CallbackServer((host, port), _CallbackHandler)]
    if host == "localhost":
        try:
            servers.append(_IPv6CallbackServer(("::1", port), _CallbackHandler))
        except OSError as error:
            if error.errno not in {errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT}:
                servers[0].server_close()
                raise
    return servers


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackServer
    # Requests are served one at a time: a connection that sends nothing must
    # not hold up the real answer.
    timeout = 2

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path != self.server.callback_path or not (
            "code" in query or "error" in query
        ):
            # A browser also asks for things like its tab icon; only
            # WordPress.com's answer ends the wait.
            self._reply(404, b"Not found.\n")
            return
        if query.get("state") != [self.server.expected_state]:
            # Any page can open this address. Ending the wait would free the
            # port for another program to take the real answer.
            self._reply(400, b"This is not the login sop is waiting for.\n")
            return
        host = self.headers.get("Host", "localhost")
        self.server.redirect_url = f"http://{host}{self.path}"
        self._reply(200, b"Login received. You can close this tab and return to sop.\n")

    def _reply(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def _site_choice(config: Config) -> str:
    """The approval page starts on the account's first site, whichever site
    the address names, and its site list has no search box."""
    if not config.site:
        return ""
    return (
        f"Choose {config.site} before you approve: WordPress.com may start on "
        "another of your sites. With many sites, open the list and press "
        "⌘F (Ctrl+F) to find it."
    )


def login(config: Config, *, manual: bool) -> Path:
    """Run OAuth login and return the token path."""

    if refusal := app_refusal(config):
        raise ConfigError(refusal)
    state = secrets.token_urlsafe(24)

    if manual:
        redirect_uri = config.redirect_uri
        authorize_url = build_authorize_url(
            config, redirect_uri=redirect_uri, state=state
        )
        print("Open this URL in a browser:\n")
        print(authorize_url)
        if choice := _site_choice(config):
            print(f"\n{choice}")
        print("\nAfter approval, paste the complete redirected URL.")
        redirect_url = input("> ").strip()
    else:
        host, port, path = _callback_address(config.redirect_uri)
        redirect_uri = config.redirect_uri
        try:
            servers = _callback_servers(host, port)
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise AuthError(
                    f"Could not listen on port {port} for WordPress.com ({error})."
                ) from error
            raise AuthError(
                f"Another program is using port {port}, where `sop login` waits "
                f"for WordPress.com ({error}). Close it and run `sop login` again. "
                "Don't switch to `sop login --manual` on this computer: the "
                "browser would still bring your login to that program."
            ) from error
        try:
            for server in servers:
                server.callback_path = path
                server.expected_state = state
            authorize_url = build_authorize_url(
                config, redirect_uri=redirect_uri, state=state
            )
            print("Opening WordPress.com in your browser. Approve access there.")
            if choice := _site_choice(config):
                print(choice)
            # Flushed, so whoever reads this through a pipe, such as an agent
            # running it in the background, sees the address before the wait.
            print(
                f"If no browser opens, visit this address:\n\n{authorize_url}\n",
                flush=True,
            )
            webbrowser.open(authorize_url)
            redirect_url = _wait_for_callback(servers)
        finally:
            for server in servers:
                server.server_close()

    code = _code_from_redirect(redirect_url, state)
    payload = exchange_code(config, code=code, redirect_uri=redirect_uri)
    site = config.site or ""
    if not token_matches_site(payload, site) and not can_read_stats(payload, site):
        raise AuthError(
            f"The granted token (blog: {granted_blog(payload)}) cannot read "
            f"stats for {site}, so it was not saved. Select {site} on the "
            "authorization screen, or confirm your account can view its stats."
        )
    payload = {**payload, "verified_site": site}
    save_token(payload, config.token_path)
    return config.token_path
