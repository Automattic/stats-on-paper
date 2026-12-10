"""WordPress.com OAuth login and token storage."""

from __future__ import annotations

import json
import secrets
import time
import webbrowser
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from sop.client import error_code, short_code
from sop.config import Config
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
    """Read the private token file as a JSON object."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise AuthError(f"No token found at {path}. Run `sop login` first.") from error
    except (OSError, json.JSONDecodeError) as error:
        raise AuthError(f"Could not read token file {path}: {error}") from error
    if not isinstance(payload, dict):
        raise AuthError(f"Token file {path} is not a JSON object.")
    return payload


def saved_token_path(config: Config) -> Path:
    """The token file to read: the site's own, else the shared file.

    A site that has never logged in with its own file reads the shared one.
    If that token is for another site, the usual mismatch error asks for
    `sop login`, which then writes the site's own file.
    """

    shared = config.shared_token_path
    if config.token_path.exists() or shared is None or not shared.exists():
        return config.token_path
    return shared


def load_access_token(path: Path) -> str:
    """Read the access token from the private token file."""

    payload = load_token_payload(path)
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise AuthError(f"Token file {path} does not contain an access_token.")
    return token


def save_token(payload: Mapping[str, Any], path: Path) -> None:
    """Atomically write a token file with mode ``0600``."""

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

    # A folder that already exists keeps its permissions: it may be shared,
    # such as the home folder, and the file's own 0600 is what protects it.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private_json(path, safe_payload, sort_keys=True)


def token_matches_site(payload: Mapping[str, Any], site: str) -> bool:
    """Whether a token payload grants the configured site.

    The authorization screen's `blog` parameter is a request, not a
    guarantee: the user can approve a different blog, and the token response
    names the blog that was actually granted. Matches on the numeric blog id
    or the blog URL hostname; a mapped custom domain can make the hostname
    comparison fail for the right blog, so callers must name the granted
    blog in their error message.
    """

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
    """Name the blog a token payload was granted for, for error messages."""

    blog = payload.get("blog_url") or payload.get("blog_id")
    return str(blog) if blog else "an unknown blog"


def build_authorize_url(config: Config, *, redirect_uri: str, state: str) -> str:
    """Build the authorization URL for the configured scope.

    `stats` requests a least-privilege single-site token and names the blog.
    `site` requests no scope, which WordPress.com answers with full access to
    the one site picked, and names the blog: its orders endpoint refuses a
    stats token. `global` requests one token covering every site the account
    can access, so no blog is named.
    """

    if not config.client_id:
        raise AuthError("OAuth login requires WPCOM_CLIENT_ID.")
    query: dict[str, str] = {
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    }
    if config.oauth_scope != "site":
        query["scope"] = config.oauth_scope
    if config.oauth_scope != "global":
        if not config.site:
            raise AuthError(
                f"OAuth login requires WPCOM_SITE for a {config.oauth_scope} token."
            )
        query["blog"] = config.site
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def can_read_stats(payload: Mapping[str, Any], site: str) -> bool:
    """Ask WordPress.com whether a token can read a site's stats.

    A mapped custom domain makes the token's `blog_url` report the internal
    ``*.wordpress.com`` address, so a textual comparison can reject a correct
    grant. The API resolves domain aliases itself; its answer is the truth.
    """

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

    if not config.client_id or not config.client_secret:
        raise AuthError("OAuth login requires WPCOM_CLIENT_ID and WPCOM_CLIENT_SECRET.")
    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "client_id": config.client_id,
                "client_secret": config.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
            timeout=30,
        )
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


def _wait_for_callback(server: _CallbackServer) -> str:
    """Serve requests until WordPress.com's redirect arrives or time runs out."""

    deadline = time.monotonic() + CALLBACK_WAIT_SECONDS
    while server.redirect_url is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AuthError(
                "Timed out waiting for approval in the browser. Run `sop login` again."
            )
        server.timeout = remaining
        server.handle_request()
    return server.redirect_url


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


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackServer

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
    """Say which site to choose on WordPress.com's approval page.

    The page starts on the account's first site, whichever site the address
    names, and its site list has no search box. A global login names no site.
    """
    if config.oauth_scope == "global" or not config.site:
        return ""
    return (
        f"Choose {config.site} before you approve: WordPress.com may start on "
        "another of your sites. With many sites, open the list and press "
        "⌘F (Ctrl+F) to find it."
    )


def login(config: Config, *, manual: bool) -> Path:
    """Run OAuth login and return the token path."""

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
            server = _CallbackServer((host, port), _CallbackHandler)
        except OSError as error:
            raise AuthError(
                f"Could not listen on port {port} for WordPress.com ({error}). "
                "Close whatever is using it, or run `sop login --manual`."
            ) from error
        server.callback_path = path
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
        try:
            redirect_url = _wait_for_callback(server)
        finally:
            server.server_close()

    code = _code_from_redirect(redirect_url, state)
    payload = exchange_code(config, code=code, redirect_uri=redirect_uri)
    if config.oauth_scope != "global" and config.site:
        if not token_matches_site(payload, config.site) and not can_read_stats(
            payload, config.site
        ):
            raise AuthError(
                f"The granted token (blog: {granted_blog(payload)}) cannot read "
                f"stats for {config.site}, so it was not saved. Select "
                f"{config.site} on the authorization screen, or confirm your "
                "account can view its stats."
            )
        payload = {**payload, "verified_site": config.site}
    save_token(payload, config.token_path)
    return config.token_path
