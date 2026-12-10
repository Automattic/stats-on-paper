"""What a `sop push` setup still needs, without showing any secret.

`sop check` exists for the person setting Stats on Paper up and for an AI agent
helping them: each step says whether it is done and, if not, exactly what to
do next. Values that are credentials are reported as set or missing, never
printed.
"""

from __future__ import annotations

from dataclasses import dataclass

from sop.auth import (
    AuthError,
    granted_blog,
    load_access_token,
    load_token_payload,
    saved_token_path,
    token_matches_site,
)
from sop.config import Config
from sop.service import source_url_refusal
from sop.trmnl import TRMNL_PANELS

SCHEDULE_MARKER = "# stats-on-paper"


@dataclass(frozen=True)
class Step:
    name: str
    done: bool
    detail: str
    required: bool = True


def push_setup(config: Config, *, schedule: str | None) -> list[Step]:
    """Each step `sop push` depends on, in the order a person does them.

    `schedule` is the user's crontab: empty when there is none, None when this
    system has no `crontab` command.
    """

    if config.source == "url":
        steps = [_source(config)]
    else:
        login = _login(config)
        steps = [_site(config), _app(config, logged_in=login.done), login]
    steps += [_plugin(config), _model(config), _screen(config), _schedule(schedule)]
    return steps


def _source(config: Config) -> Step:
    if not config.source_url:
        return Step(
            "Stats source",
            False,
            "Set SOP_SOURCE_URL in .env to the other sop serve's address.",
        )
    refusal = source_url_refusal(config)
    if refusal is not None:
        return Step("Stats source", False, refusal)
    return Step("Stats source", True, f"another sop serve at {config.source_url}")


def _site(config: Config) -> Step:
    if config.site:
        return Step("Site", True, config.site)
    return Step(
        "Site",
        False,
        "Set WPCOM_SITE in .env to your site's address, such as example.com.",
    )


def _app(config: Config, *, logged_in: bool) -> Step:
    if config.client_id and config.client_secret:
        return Step(
            "WordPress.com app", True, "WPCOM_CLIENT_ID and WPCOM_CLIENT_SECRET are set"
        )
    if logged_in:
        # Only `sop login` uses the app; a push needs just the saved login.
        return Step("WordPress.com app", True, "not needed while the saved login works")
    return Step(
        "WordPress.com app",
        False,
        "Create an app at https://developer.wordpress.com/apps/new with the "
        f"redirect URL {config.redirect_uri}, then put its Client ID and Client "
        "Secret in .env as WPCOM_CLIENT_ID and WPCOM_CLIENT_SECRET.",
    )


def _login(config: Config) -> Step:
    todo = "Run `uv run sop login` and approve access in the browser."
    try:
        token_path = saved_token_path(config)
        # `sop push` reads the access token itself, so a file without one is
        # no login.
        load_access_token(token_path)
        payload = load_token_payload(token_path)
    except AuthError:
        return Step("WordPress.com login", False, todo)
    site = config.site or ""
    if payload.get("scope") == "stats" and config.oauth_scope != "stats":
        return Step(
            "WordPress.com login",
            False,
            "The saved token reads only stats, not the login "
            f"WPCOM_SCOPE={config.oauth_scope} asks for. {todo}",
        )
    if (
        payload.get("scope") == "global"
        or payload.get("verified_site") == site
        or (site and token_matches_site(payload, site))
    ):
        return Step("WordPress.com login", True, f"token for {site or 'every site'}")
    return Step(
        "WordPress.com login",
        False,
        f"The saved token is for {granted_blog(payload)}, not {site}. {todo}",
    )


def _plugin(config: Config) -> Step:
    url = config.trmnl_webhook_url or ""
    if url.lower().startswith("https://"):
        return Step("TRMNL plugin", True, "SOP_TRMNL_WEBHOOK_URL is set")
    problem = "must start with https://; copy it again" if url else "is missing"
    return Step(
        "TRMNL plugin",
        False,
        f"SOP_TRMNL_WEBHOOK_URL {problem}. In TRMNL, add the Webhook Image plugin "
        "and put its Webhook URL in .env as SOP_TRMNL_WEBHOOK_URL.",
    )


def _model(config: Config) -> Step:
    if config.panel in TRMNL_PANELS:
        return Step(
            "TRMNL model", True, f"{config.panel} ({TRMNL_PANELS[config.panel]})"
        )
    models = ", ".join(f"{name} ({label})" for name, label in TRMNL_PANELS.items())
    return Step("TRMNL model", False, f"Set SOP_PANEL in .env to one of: {models}.")


def _screen(config: Config) -> Step:
    """Which screen a push draws. Only some sites are stores, so it is the
    person's choice, and the store screen needs the store's data fetched.
    Fetching it needs a login that may read it on either screen:
    WordPress.com's orders endpoint refuses a login that reads only stats."""

    # The sop serve a second sop reads from does the fetching, with its own
    # settings.
    fetching = (
        "if the sop serve it reads from fetches with SOP_COMMERCE=true and "
        "WPCOM_SCOPE=site"
        if config.source == "url"
        else "with SOP_COMMERCE=true and WPCOM_SCOPE=site"
    )
    if config.view not in {"stats", "commerce"}:
        return Step(
            "Screen", False, f"SOP_VIEW is {config.view}; set it to stats or commerce."
        )
    if (
        config.source == "direct"
        and config.commerce
        and config.oauth_scope == "stats"
        and _saved_scope(config) != "global"
    ):
        return Step(
            "Screen",
            False,
            "SOP_COMMERCE=true fetches the store's orders, which a login that "
            "reads only stats may not: set WPCOM_SCOPE=site in .env, then run "
            "`uv run sop login` again. For a site without a WooCommerce store, "
            "set SOP_COMMERCE=false and SOP_VIEW=stats.",
        )
    if config.view == "stats":
        return Step(
            "Screen",
            True,
            "traffic: views and visitors. A WooCommerce store can show its "
            f"sales instead with SOP_VIEW=commerce, {fetching}.",
        )
    store = "store: sales, orders, and the share of visitors who ordered"
    if config.source == "url":
        return Step("Screen", True, f"{store}, {fetching}")
    if not config.commerce:
        return Step(
            "Screen",
            False,
            "SOP_VIEW=commerce draws the store screen, which needs "
            "SOP_COMMERCE=true in .env. For a site without a WooCommerce store, "
            "set SOP_VIEW=stats.",
        )
    return Step("Screen", True, store)


def _saved_scope(config: Config) -> object:
    """The scope the saved login was granted, which is what a push fetches
    with; WPCOM_SCOPE only says what the next `sop login` asks for."""

    try:
        return load_token_payload(saved_token_path(config)).get("scope")
    except AuthError:
        return None


def _schedule(schedule: str | None) -> Step:
    if schedule is None:
        return Step(
            "Hourly schedule",
            False,
            "This system has no crontab; run `sop push` hourly another way.",
            required=False,
        )
    if SCHEDULE_MARKER in schedule:
        return Step("Hourly schedule", True, "installed in crontab", required=False)
    return Step(
        "Hourly schedule",
        False,
        "Not installed. Step 4 of trmnl/README.md has the line to run.",
        required=False,
    )
