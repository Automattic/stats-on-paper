"""Settings from the environment and `.env`. The renderer never reads them."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal, cast, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

from sop.models import PERIODS
from sop.render.format import AGED_AFTER_SECONDS


class ConfigError(ValueError):
    """A configuration value is missing or invalid."""


# Stats on Paper's own WordPress.com app. It is a Native app, so WordPress.com
# asks it for no secret, and it registers only `SHARED_REDIRECT_URI`.
SHARED_CLIENT_ID = "155360"
SHARED_REDIRECT_URI = "http://localhost:7670/callback"


# Where the numbers come from: WordPress.com, Parse.ly, or another `sop serve`.
Source = Literal["direct", "parsely", "url"]


@dataclass(frozen=True)
class Config:
    client_id: str
    client_secret: str | None
    site: str | None
    redirect_uri: str
    token_path: Path
    cache_dir: Path
    series_days: int
    poll_interval_seconds: int
    source: Source
    source_url: str | None
    parsely_site_id: str | None
    parsely_api_secret: str | None
    parsely_time_zone: str | None
    serve_token: str | None
    view: str
    period: str
    panel: str | None
    trmnl_webhook_url: str | None

    @property
    def commerce(self) -> bool:
        """Whether to fetch the store's orders: only the store screen draws them."""
        return self.view == "commerce"

    @property
    def oauth_scope(self) -> Literal["stats", "site"]:
        """What `sop login` asks for: WordPress.com's orders endpoint needs full
        access to the site."""
        return "site" if self.commerce else "stats"

    @property
    def uses_shared_app(self) -> bool:
        """Whether `sop login` uses Stats on Paper's app, not the person's own."""
        return self.client_id == SHARED_CLIENT_ID


_ENV_FOR_FIELD = {
    "site": "WPCOM_SITE",
    "source_url": "SOP_SOURCE_URL",
    "parsely_site_id": "PARSELY_SITE_ID",
    "parsely_api_secret": "PARSELY_API_SECRET",
    "parsely_time_zone": "PARSELY_TIME_ZONE",
    "serve_token": "SOP_SERVE_TOKEN",
    "panel": "SOP_PANEL",
    "trmnl_webhook_url": "SOP_TRMNL_WEBHOOK_URL",
}


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def _setting(name: str, default: str) -> str:
    """A blank setting, as `.env.example` ships them, counts as unset."""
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


def _source() -> Source:
    value = _setting("SOP_SOURCE", "direct").lower()
    if value not in get_args(Source):
        raise ConfigError(
            "SOP_SOURCE must be 'direct', 'parsely', or 'url'. See .env.example."
        )
    return cast(Source, value)


def _period() -> str:
    value = _setting("SOP_PERIOD", "today").lower()
    if value not in PERIODS:
        raise ConfigError(f"SOP_PERIOD must be one of: {', '.join(PERIODS)}.")
    return value


def _time_zone(name: str) -> str | None:
    value = _optional(name)
    if value is None:
        return None
    try:
        # A name without a slash is mostly a fixed offset, such as EST, which
        # would be an hour off all summer.
        if "/" not in value and value != "UTC":
            raise ZoneInfoNotFoundError(value)
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise ConfigError(
            f"{name} is not a time zone this computer knows. Write it as a city's, "
            "such as America/New_York, or UTC. A minimal Linux may need its tzdata "
            "package first."
        ) from error
    return value


def site_key(site: str) -> str:
    """A site name safe in a file name. A name that had to change gets a hash
    of itself, so café.example and cafè.example never share a login."""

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

    source = _source()
    site = _optional("WPCOM_SITE")
    if site and "/" in site:
        raise ConfigError(
            "WPCOM_SITE is the site's address alone, such as example.com or "
            "example.wordpress.com, without https:// or a slash."
        )
    # Read only for Parse.ly, so a leftover one never stops another source.
    parsely = source == "parsely"
    parsely_site_id = _optional("PARSELY_SITE_ID") if parsely else None
    if parsely_site_id and "/" in parsely_site_id:
        raise ConfigError(
            "PARSELY_SITE_ID is the Site ID as your Parse.ly dashboard shows it, "
            "such as example.com, without https:// or a slash."
        )
    config = Config(
        client_id=_optional("WPCOM_CLIENT_ID") or SHARED_CLIENT_ID,
        client_secret=_optional("WPCOM_CLIENT_SECRET"),
        site=site,
        redirect_uri=_setting("WPCOM_REDIRECT_URI", SHARED_REDIRECT_URI),
        token_path=_token_path(site),
        cache_dir=Path(
            _setting("SOP_CACHE_DIR", str(Path.home() / ".cache" / "sop"))
        ).expanduser(),
        series_days=_positive_int("SOP_SERIES_DAYS", 30),
        # Any longer and every on-schedule frame would say "Refresh delayed".
        poll_interval_seconds=_positive_int(
            "SOP_POLL_INTERVAL_SECONDS", 3600, maximum=AGED_AFTER_SECONDS
        ),
        source=source,
        source_url=_optional("SOP_SOURCE_URL"),
        parsely_site_id=parsely_site_id,
        parsely_api_secret=_optional("PARSELY_API_SECRET") if parsely else None,
        parsely_time_zone=_time_zone("PARSELY_TIME_ZONE") if parsely else None,
        serve_token=_optional("SOP_SERVE_TOKEN"),
        view=_setting("SOP_VIEW", "stats"),
        period=_period(),
        panel=_optional("SOP_PANEL"),
        trmnl_webhook_url=_optional("SOP_TRMNL_WEBHOOK_URL"),
    )

    if source == "url":
        require(config, "source_url")
    return config


def app_refusal(config: Config) -> str | None:
    """Why `sop login` cannot use these app settings, or None. Checked at login,
    not on load: a push needs only the saved login."""

    if not config.uses_shared_app:
        return None
    if config.client_secret:
        # Sent with the shared app's ID, the secret would go to an app it does
        # not belong to.
        return (
            "WPCOM_CLIENT_SECRET is set, but Stats on Paper's WordPress.com app "
            "takes no secret. Set WPCOM_CLIENT_ID to your own app's ID to log in "
            "with it, or clear WPCOM_CLIENT_SECRET. See .env.example."
        )
    if config.redirect_uri != SHARED_REDIRECT_URI:
        # WordPress.com would refuse it on its own page, without saying why.
        return (
            "WPCOM_REDIRECT_URI applies only to your own WordPress.com app: "
            f"Stats on Paper's accepts only {SHARED_REDIRECT_URI}. Clear "
            "WPCOM_REDIRECT_URI, or set WPCOM_CLIENT_ID to the app that "
            "registered it. See .env.example."
        )
    return None


def require(config: Config, *fields: str) -> None:
    """Fail naming the setting to fill in when a needed value is absent."""

    for field in fields:
        env_name = _ENV_FOR_FIELD[field]
        if not getattr(config, field):
            raise ConfigError(
                f"Missing {env_name}. Set it in .env and try again; if there is "
                "no .env yet, copy .env.example to .env first."
            )
