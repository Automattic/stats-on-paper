"""What a `sop push` setup still needs: each step is done or says what to do
next. Credentials show as set or missing, never their values."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from sop.auth import (
    AuthError,
    granted_blog,
    load_access_token,
    load_token_payload,
    token_matches_site,
)
from sop.config import Config, app_refusal
from sop.schedule import ScheduleState
from sop.service import source_url_refusal
from sop.trmnl import TRMNL_PANELS, failure_note

SCHEDULE_STEP = "Schedule"


@dataclass(frozen=True)
class Step:
    name: str
    done: bool
    detail: str
    required: bool = True


def push_setup(config: Config, *, schedule: ScheduleState) -> list[Step]:
    """Each step of a TRMNL setup, in the order a person does them."""

    if config.source == "url":
        steps = [_source(config)]
    else:
        login = _login(config)
        steps = [_site(config), _app(config, logged_in=login.done), login]
    steps += [_plugin(config), _model(config), _screen(config)]
    return [*steps, *_failed_push(config), _schedule(schedule)]


def push_refusal(config: Config) -> str | None:
    """Why `sop push` cannot draw for a TRMNL as configured, or None.

    TRMNL shows an uploaded picture as it is, so the panel must be a TRMNL's.
    """

    for step in (_plugin(config), _model(config)):
        if not step.done:
            return step.detail
    return None


def _source(config: Config) -> Step:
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
    if refusal := app_refusal(config):
        # Only `sop login` uses the app; a push needs just the saved login.
        return Step("WordPress.com app", False, refusal, required=not logged_in)
    if config.uses_shared_app:
        detail = "Stats on Paper's shared app"
    elif config.client_secret:
        detail = "your own: WPCOM_CLIENT_ID and WPCOM_CLIENT_SECRET are set"
    else:
        detail = (
            "your own: WPCOM_CLIENT_ID is set with no secret, as a Native app "
            "needs; a Web app also needs WPCOM_CLIENT_SECRET"
        )
    return Step("WordPress.com app", True, detail)


def _login(config: Config) -> Step:
    todo = "Run `uv run sop login` and approve access in the browser."
    try:
        # `sop push` reads the access token itself, so a file without one is
        # no login.
        load_access_token(config.token_path)
        payload = load_token_payload(config.token_path)
    except AuthError:
        return Step("WordPress.com login", False, todo)
    site = config.site or ""
    if payload.get("scope") == "stats" and config.commerce:
        return Step(
            "WordPress.com login",
            False,
            "The saved token reads only stats, and the store screen needs full "
            f"access to the site. {todo}",
        )
    if site and token_matches_site(payload, site):
        return Step("WordPress.com login", True, f"token for {site}")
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
    found = f"SOP_PANEL is {config.panel}, not a TRMNL model. " if config.panel else ""
    return Step(
        "TRMNL model", False, f"{found}Set SOP_PANEL in .env to one of: {models}."
    )


def _screen(config: Config) -> Step:
    """Which screen a push draws: only some sites are stores, so it is the
    person's choice."""

    if config.view == "stats":
        return Step(
            "Screen",
            True,
            "traffic: views and visitors. A WooCommerce store can show its sales "
            "instead with SOP_VIEW=commerce.",
        )
    if config.view != "commerce":
        return Step(
            "Screen", False, f"SOP_VIEW is {config.view}; set it to stats or commerce."
        )
    store = "store: sales, orders, and conversion (orders per visitor)"
    if config.source == "url":
        return Step("Screen", True, f"{store}, if the sop serve it reads from has it")
    return Step("Screen", True, store)


def _failed_push(config: Config) -> list[Step]:
    """Why the last push failed. A schedule fails where nobody looks, and TRMNL
    goes on showing the last picture."""

    if not config.trmnl_webhook_url:
        return []
    note = failure_note(config.cache_dir, config.trmnl_webhook_url)
    if not note.exists():
        return []
    failure = json.loads(note.read_text(encoding="utf-8"))
    at = datetime.fromisoformat(failure["at"])
    return [
        Step(
            "Last push",
            False,
            f"failed on {at:%Y-%m-%d at %H:%M}. {failure['error']} Then run "
            "`uv run sop push`.",
        )
    ]


def _schedule(schedule: ScheduleState) -> Step:
    return Step(
        SCHEDULE_STEP, schedule.installed, schedule.detail, required=schedule.supported
    )
