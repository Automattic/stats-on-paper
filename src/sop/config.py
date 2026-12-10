"""Environment-based configuration.

The renderer never imports this module. Configuration belongs above the
``StatsSnapshot`` seam.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

from sop.render.format import AGED_AFTER_SECONDS


class ConfigError(ValueError):
    """A configuration value is missing or invalid."""


# What `sop login` asks WordPress.com for: one site's stats, or full access to
# one site, which its orders endpoint needs for the store screen.
Scope = Literal["stats", "site"]


@dataclass(frozen=True)
class Config:
    """Configuration read from environment variables and ``.env``."""

    client_id: str | None
    client_secret: str | None
    site: str | None
    redirect_uri: str
    token_path: Path
    cache_dir: Path
    series_days: int
    poll_interval_seconds: int
    source: Literal["direct", "url"]
    source_url: str | None
    serve_token: str | None
    view: str
    panel: str | None
    trmnl_webhook_url: str | None

    @property
    def commerce(self) -> bool:
        """Whether to fetch the store's orders: only the store screen draws them."""
        return self.view == "commerce"

    @property
    def oauth_scope(self) -> Scope:
        return "site" if self.commerce else "stats"


_ENV_FOR_FIELD = {
    "client_id": "WPCOM_CLIENT_ID",
    "client_secret": "WPCOM_CLIENT_SECRET",
    "site": "WPCOM_SITE",
    "source_url": "SOP_SOURCE_URL",
    "serve_token": "SOP_SERVE_TOKEN",
    "panel": "SOP_PANEL",
    "trmnl_webhook_url": "SOP_TRMNL_WEBHOOK_URL",
}


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def _setting(name: str, default: str) -> str:
    """Read a string setting, treating blank as unset.

    `.env.example` ships optional settings as blank lines, and a blank path
    would otherwise point at the current directory.
    """

    return os.getenv(name, "").strip() or default


def _positive_int(name: str, default: int, *, maximum: int | None = None) -> int:
    raw = _setting(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigError(
            f"{name} must be a whole number; got {raw!r}. See .env.example."
        ) from error
    if value < 1:
        raise ConfigError(f"{name} must be at least 1. See .env.example.")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be at most {maximum}. See .env.example.")
    return value


def site_key(site: str) -> str:
    """A site name made safe to use in a file name.

    Two names that differ only where a file name cannot follow them, such as
    café.example and cafè.example, must not share a cache or a login, so a
    short hash of the whole name follows any name that had to change.
    """

    name = site.strip().lower()
    safe = re.sub(r"[^a-z0-9.-]", "_", name)
    if safe == name:
        return safe
    return f"{safe}-{sha256(name.encode('utf-8')).hexdigest()[:8]}"


def _token_path(site: str | None) -> Path:
    """One file per site, so two installs on one computer keep their logins."""

    chosen = _setting("SOP_TOKEN_PATH", "")
    if chosen:
        return Path(chosen).expanduser()
    name = f"token-{site_key(site)}.json" if site else "token.json"
    return Path.home() / ".config" / "sop" / name


def load_config() -> Config:
    """Load configuration; each command then names what it needs with `require`."""

    load_dotenv()

    source_value = _setting("SOP_SOURCE", "direct").lower()
    if source_value not in {"direct", "url"}:
        raise ConfigError("SOP_SOURCE must be 'direct' or 'url'. See .env.example.")
    source: Literal["direct", "url"] = "url" if source_value == "url" else "direct"

    site = _optional("WPCOM_SITE")
    if site and "/" in site:
        # A pasted address fails the login's site check and heads every frame
        # with "https".
        raise ConfigError(
            "WPCOM_SITE is the site's address alone, such as example.com or "
            "example.wordpress.com, without https:// or a slash."
        )
    config = Config(
        client_id=_optional("WPCOM_CLIENT_ID"),
        client_secret=_optional("WPCOM_CLIENT_SECRET"),
        site=site,
        # `sop login` listens here for WordPress.com's answer, so it has a port.
        redirect_uri=_setting("WPCOM_REDIRECT_URI", "http://localhost:7670/callback"),
        token_path=_token_path(site),
        cache_dir=Path(
            _setting("SOP_CACHE_DIR", str(Path.home() / ".cache" / "sop"))
        ).expanduser(),
        series_days=_positive_int("SOP_SERIES_DAYS", 30),
        # The panel marks numbers older than this "Refresh delayed", so a
        # longer interval would raise that warning on every on-schedule frame.
        poll_interval_seconds=_positive_int(
            "SOP_POLL_INTERVAL_SECONDS", 3600, maximum=AGED_AFTER_SECONDS
        ),
        source=source,
        source_url=_optional("SOP_SOURCE_URL"),
        serve_token=_optional("SOP_SERVE_TOKEN"),
        # The view name is validated where the views live, at render time, so
        # there is one list of valid names rather than two.
        view=_setting("SOP_VIEW", "stats"),
        panel=_optional("SOP_PANEL"),
        # Checked by `sop push`, the only command that uses it, so a typo here
        # never stops `fetch`, `render`, or a wired panel.
        trmnl_webhook_url=_optional("SOP_TRMNL_WEBHOOK_URL"),
    )

    if source == "url":
        require(config, "source_url")
    return config


def require(config: Config, *fields: str) -> None:
    """Fail naming the environment variable to set when a needed value is absent.

    Commands load configuration once and then state what they need, so the
    same `.env` is never parsed twice to answer two questions.
    """

    for field in fields:
        if field not in _ENV_FOR_FIELD:
            raise ValueError(f"Unknown required configuration field: {field}")
        if not getattr(config, field):
            env_name = _ENV_FOR_FIELD[field]
            raise ConfigError(
                f"Missing {env_name}. Set it in .env and try again; if there is "
                "no .env yet, copy .env.example to .env first."
            )
