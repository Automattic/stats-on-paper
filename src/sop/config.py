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
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

from sop.render.format import AGED_AFTER_SECONDS


class ConfigError(ValueError):
    """A configuration value is missing or invalid."""


@dataclass(frozen=True)
class Config:
    """Configuration read from environment variables and ``.env``."""

    client_id: str | None
    client_secret: str | None
    site: str | None
    oauth_scope: Literal["stats", "global"]
    redirect_uri: str
    token_path: Path
    cache_dir: Path
    series_days: int
    poll_interval_seconds: int
    timezone: str
    source: Literal["direct", "url"]
    source_url: str | None
    serve_token: str | None
    commerce: bool
    view: str
    panel: str | None
    trmnl_webhook_url: str | None
    # The one token file every site shares when it has no file of its own.
    # Read only while `token_path` does not exist; `sop login` never writes it.
    shared_token_path: Path | None = None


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


def _boolean(name: str, default: bool = False) -> bool:
    raw = _setting(name, str(default)).lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false; got {raw!r}. See .env.example.")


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


def _token_paths(
    site: str | None, scope: Literal["stats", "global"]
) -> tuple[Path, Path | None]:
    """Where `sop login` saves the token, and the shared file to fall back on.

    A stats token grants one site, so each site gets its own file and two
    installs on one computer never overwrite each other's login. A global
    token grants every site, so it keeps the one shared file.
    """

    chosen = _setting("SOP_TOKEN_PATH", "")
    if chosen:
        return Path(chosen).expanduser(), None
    directory = Path.home() / ".config" / "sop"
    shared = directory / "token.json"
    if scope == "global" or not site:
        return shared, None
    return directory / f"token-{site_key(site)}.json", shared


def load_config(*, required: tuple[str, ...] = ()) -> Config:
    """Load configuration and validate only the values a command needs."""

    load_dotenv()

    scope_value = _setting("WPCOM_SCOPE", "stats").lower()
    if scope_value not in {"stats", "global"}:
        raise ConfigError("WPCOM_SCOPE must be 'stats' or 'global'. See .env.example.")
    oauth_scope: Literal["stats", "global"] = (
        "global" if scope_value == "global" else "stats"
    )

    source_value = _setting("SOP_SOURCE", "direct").lower()
    if source_value not in {"direct", "url"}:
        raise ConfigError("SOP_SOURCE must be 'direct' or 'url'. See .env.example.")
    source: Literal["direct", "url"] = "url" if source_value == "url" else "direct"

    timezone = _setting("SOP_TZ", "UTC")
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as error:
        raise ConfigError(
            f"SOP_TZ names an unknown timezone: {timezone!r}. See .env.example."
        ) from error

    site = _optional("WPCOM_SITE")
    token_path, shared_token_path = _token_paths(site, oauth_scope)

    config = Config(
        client_id=_optional("WPCOM_CLIENT_ID"),
        client_secret=_optional("WPCOM_CLIENT_SECRET"),
        site=site,
        oauth_scope=oauth_scope,
        # `sop login` listens here for WordPress.com's answer, so it has a port.
        redirect_uri=_setting("WPCOM_REDIRECT_URI", "http://localhost:7670/callback"),
        token_path=token_path,
        cache_dir=Path(
            _setting("SOP_CACHE_DIR", str(Path.home() / ".cache" / "sop"))
        ).expanduser(),
        series_days=_positive_int("SOP_SERIES_DAYS", 30),
        # The panel marks numbers older than this "Refresh delayed", so a
        # longer interval would raise that warning on every on-schedule frame.
        poll_interval_seconds=_positive_int(
            "SOP_POLL_INTERVAL_SECONDS", 3600, maximum=AGED_AFTER_SECONDS
        ),
        timezone=timezone,
        source=source,
        source_url=_optional("SOP_SOURCE_URL"),
        serve_token=_optional("SOP_SERVE_TOKEN"),
        commerce=_boolean("SOP_COMMERCE"),
        # The view name is validated where the views live, at render time, so
        # there is one list of valid names rather than two.
        view=_setting("SOP_VIEW", "stats"),
        panel=_optional("SOP_PANEL"),
        # Checked by `sop push`, the only command that uses it, so a typo here
        # never stops `fetch`, `render`, or a wired panel.
        trmnl_webhook_url=_optional("SOP_TRMNL_WEBHOOK_URL"),
        shared_token_path=shared_token_path,
    )

    required_fields = list(required)
    if source == "url" and "source_url" not in required_fields:
        required_fields.append("source_url")
    require(config, *required_fields)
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
