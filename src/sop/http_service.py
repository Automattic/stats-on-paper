"""Thin Flask routes around the snapshot and renderer core."""

from __future__ import annotations

import hmac
import logging
from collections.abc import Callable
from functools import wraps
from hashlib import sha256
from io import BytesIO
from typing import Any, TypeVar, cast

from flask import Flask, Response, jsonify, request, send_file
from flask.json.provider import DefaultJSONProvider

from sop.cache import SnapshotCache
from sop.client import AuthenticationError
from sop.config import ConfigError
from sop.models import StatsSnapshot
from sop.render import render
from sop.render.layout import VIEWS, UnsupportedView
from sop.render.output import encode_png
from sop.render.palette import get_profile
from sop.service import (
    UPSTREAM_LOGIN_REJECTED,
    UPSTREAM_SETUP_ERROR,
    SnapshotService,
)

LOGGER = logging.getLogger(__name__)

_F = TypeVar("_F", bound=Callable[..., Any])


def create_app(
    service: SnapshotService,
    *,
    bearer_token: str | None,
    cache_max_age: float,
    default_view: str = "stats",
) -> Flask:
    """Serve the snapshot as JSON and as a panel-sized PNG.

    The default view is checked here rather than on every request: a typo in
    the configuration should stop the server starting, not answer 400 forever.
    """

    if default_view not in VIEWS:
        raise UnsupportedView(
            f"Unknown view {default_view!r}. Choose one of: {', '.join(VIEWS)}."
        )
    if bearer_token and not bearer_token.isascii():
        # HTTP clients, `sop` among them, send header text as Latin-1, so such
        # a token would never match and every reader would be locked out.
        raise ValueError(
            "SOP_SERVE_TOKEN must use only ASCII letters, digits, and "
            "punctuation, so that every HTTP client can send it."
        )
    app = Flask(__name__)
    cast(DefaultJSONProvider, app.json).sort_keys = False

    @app.errorhandler(AuthenticationError)
    def login_rejected(error: AuthenticationError) -> tuple[Response, int]:
        # A plain 500 would read downstream as a passing outage, and a `sop`
        # polling this one would show its cache instead of the dead login.
        LOGGER.error(
            "%s Then restart `sop serve`: it reads the login only when it starts.",
            error,
        )
        return jsonify({"error": UPSTREAM_LOGIN_REJECTED}), 502

    @app.errorhandler(ConfigError)
    def setup_error(error: ConfigError) -> tuple[Response, int]:
        # The fetch stopped on a setting, such as a store login refused for
        # orders. Only this log says which; a reader is told to look here.
        LOGGER.error("%s", error)
        return jsonify({"error": UPSTREAM_SETUP_ERROR}), 502

    def require_token(function: _F) -> _F:
        @wraps(function)
        def wrapped(*args: object, **kwargs: object) -> Any:
            if bearer_token:
                # Compared as bytes: compare_digest raises on non-ASCII text,
                # and any caller can send any header.
                supplied = request.headers.get("Authorization", "").encode(
                    "latin-1", "replace"
                )
                expected = f"Bearer {bearer_token}".encode("ascii")
                if not hmac.compare_digest(supplied, expected):
                    return jsonify({"error": "unauthorized"}), 401
            return function(*args, **kwargs)

        return cast(_F, wrapped)

    def conditional(response: Response, snapshot: StatsSnapshot) -> Response:
        response.direct_passthrough = False
        etag = sha256(response.get_data()).hexdigest()
        if request.if_none_match.contains(etag):
            response = Response(status=304)
        response.set_etag(etag)
        response.cache_control.no_cache = None
        response.cache_control.private = True
        # Only what is left of the snapshot's life: a full interval would let
        # a client keep hour-old numbers for another hour, or keep an outage's
        # fallback after the outage ends.
        response.cache_control.max_age = int(
            SnapshotCache.seconds_fresh(snapshot, max_age=cache_max_age)
        )
        return response

    @app.get("/v1/stats.json")
    @require_token
    def stats_json() -> Response:
        snapshot = service.get_snapshot(max_age=cache_max_age)
        return conditional(jsonify(snapshot.to_public_json()), snapshot)

    @app.get("/v1/screen.png")
    @require_token
    def screen_png() -> Response | tuple[Response, int]:
        try:
            profile = get_profile(request.args.get("panel", "trmnl"))
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        snapshot = service.get_snapshot(max_age=cache_max_age)
        try:
            image = render(
                snapshot, profile, view=request.args.get("view", default_view)
            )
        except UnsupportedView as error:
            # Only an unusable view name is the caller's fault; a rendering
            # failure is a defect and must stay a 500.
            return jsonify({"error": str(error)}), 400
        response = send_file(
            BytesIO(encode_png(image, profile)),
            mimetype="image/png",
            download_name="screen.png",
        )
        return conditional(response, snapshot)

    return app
