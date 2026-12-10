from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
import responses

from sop.cache import SnapshotCache
from sop.client import AuthenticationError
from sop.config import ConfigError, load_config
from sop.http_service import create_app
from sop.models import StatsSnapshot
from sop.render.layout import UnsupportedView
from sop.service import UPSTREAM_SETUP_ERROR, SnapshotService, build_service


def test_stats_route_is_root_level_and_authenticated(
    tmp_path: object, snapshot: object
) -> None:
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    app = create_app(service, bearer_token="serve-secret", cache_max_age=600)
    client = app.test_client()

    assert client.get("/v1/stats.json").status_code == 401
    response = client.get(
        "/v1/stats.json",
        headers={"Authorization": "Bearer serve-secret"},
    )

    assert response.status_code == 200
    assert response.data.startswith(b'{"schema":2,')
    assert "data" not in response.get_json()


def test_screen_route_returns_png(tmp_path: object, snapshot: object) -> None:
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token=None, cache_max_age=600).test_client()

    response = client.get("/v1/screen.png?panel=waveshare-4in26")

    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.data.startswith(b"\x89PNG")
    assert response.headers["Cache-Control"] == "private, max-age=0"
    etag = response.headers["ETag"]

    unchanged = client.get(
        "/v1/screen.png?panel=waveshare-4in26",
        headers={"If-None-Match": etag},
    )

    assert unchanged.status_code == 304
    assert unchanged.data == b""


def test_view_selects_the_screen(tmp_path: object, snapshot: object) -> None:
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token=None, cache_max_age=600).test_client()

    stats = client.get("/v1/screen.png?panel=trmnl")
    commerce = client.get("/v1/screen.png?panel=trmnl&view=commerce")

    assert commerce.status_code == 200
    assert commerce.mimetype == "image/png"
    assert commerce.data != stats.data


def test_a_bad_panel_or_view_is_refused(tmp_path: object, snapshot: object) -> None:
    """Per request it is the caller's fault (400); a typo in SOP_VIEW must
    fail once at startup, not 400 every request forever."""
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token=None, cache_max_age=600).test_client()

    assert client.get("/v1/screen.png?panel=unknown").status_code == 400
    assert client.get("/v1/screen.png?view=nope").status_code == 400

    with pytest.raises(UnsupportedView, match="Unknown view 'nope'"):
        create_app(service, bearer_token=None, cache_max_age=600, default_view="nope")


def test_screen_route_serves_the_panels_own_png_format(
    tmp_path: object, snapshot: object
) -> None:
    """The route, `sop render`, and `sop push` share one encoder, so what a
    person downloads is byte for byte what a TRMNL would be sent."""
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token=None, cache_max_age=600).test_client()

    response = client.get("/v1/screen.png?panel=trmnl-bwry")

    assert response.status_code == 200
    assert (response.data[24], response.data[25]) == (2, 3), "2-bit palette PNG"


@responses.activate
def test_a_dead_login_upstream_is_never_hidden_downstream(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: object,
    snapshot: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When WordPress.com rejects the token of the machine running `sop
    serve`, a `sop` reading from it must say so, not quietly show its cache.
    `sop serve` reads the login only when it starts, so both say to restart
    it after logging in again."""

    def rejected() -> object:
        raise AuthenticationError("WordPress.com rejected the token (401).")

    upstream = create_app(
        SnapshotService(cache=SnapshotCache(tmp_path, key="up"), fetch=rejected),
        bearer_token=None,
        cache_max_age=600,
    ).test_client()
    answer = upstream.get("/v1/stats.json")
    assert answer.status_code == 502
    assert "restart `sop serve`" in caplog.text
    assert answer.mimetype == "application/json"
    assert upstream.get("/v1/screen.png").status_code == 502

    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.lan:5000")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    downstream = build_service(load_config())
    downstream.cache.save(snapshot)
    responses.get(
        "http://stats.lan:5000/v1/stats.json",
        status=502,
        body=answer.data,
        content_type="application/json",
    )

    with pytest.raises(AuthenticationError, match=r"sop login.*restart"):
        downstream.get_snapshot(max_age=0)


@responses.activate
def test_a_setting_that_stops_the_fetch_upstream_stops_it_downstream(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: object,
    snapshot: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A fetch that stops on a setting, such as a store login refused for
    orders, holds until someone changes it. A `sop` reading from that `sop
    serve` must say so rather than push its cached sales every hour."""

    def refused() -> object:
        raise ConfigError("WordPress.com refused it for orders. Set SOP_COMMERCE.")

    upstream = create_app(
        SnapshotService(cache=SnapshotCache(tmp_path, key="up"), fetch=refused),
        bearer_token=None,
        cache_max_age=600,
    ).test_client()
    answer = upstream.get("/v1/stats.json")
    assert answer.status_code == 502
    assert answer.json == {"error": UPSTREAM_SETUP_ERROR}
    assert "SOP_COMMERCE" in caplog.text, "the server's log says which setting"

    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.lan:5000")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    downstream = build_service(load_config())
    downstream.cache.save(snapshot)
    responses.get(
        "http://stats.lan:5000/v1/stats.json",
        status=502,
        body=answer.data,
        content_type="application/json",
    )
    with pytest.raises(ConfigError, match="sop check"):
        downstream.get_snapshot(max_age=0)


def test_a_client_keeps_an_answer_only_while_its_snapshot_is_fresh(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """A snapshot ten seconds from its refresh must not buy a client another
    full interval, and an outage's fallback must be asked for again at once."""
    now = datetime.now(UTC)
    # Noon on the site's clock, so the test never straddles the site's midnight.
    site_noon = timedelta(hours=12 - now.hour)
    cache = SnapshotCache(tmp_path / "fresh", key="example.com")
    cache.save(
        replace(
            snapshot,
            fetched_at=now - timedelta(seconds=590),
            date=now.astimezone(timezone(site_noon)).date(),
            utc_offset=site_noon,
            # The fixture's sales chart ends months before this day.
            commerce=None,
        )
    )

    def no_fetch() -> StatsSnapshot:
        raise AssertionError("the cached snapshot is still fresh")

    service = SnapshotService(cache=cache, fetch=no_fetch)
    client = create_app(service, bearer_token=None, cache_max_age=600).test_client()
    fresh = client.get("/v1/stats.json")
    assert fresh.cache_control.max_age is not None
    assert 0 < fresh.cache_control.max_age <= 10

    # The fixture's numbers are months old: what a failed refresh falls back on.
    old = SnapshotService(
        cache=SnapshotCache(tmp_path / "old", key="example.com"),
        fetch=lambda: snapshot,
    )
    client = create_app(old, bearer_token=None, cache_max_age=600).test_client()
    for path in ("/v1/stats.json", "/v1/screen.png?panel=trmnl"):
        assert client.get(path).headers["Cache-Control"] == "private, max-age=0"


def test_an_odd_authorization_header_is_refused_not_crashed_on(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """Any caller can send any header; a non-ASCII one must be a 401, not a
    500 and a traceback in the server's log."""
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token="serve-secret", cache_max_age=600)
    response = client.test_client().get(
        "/v1/stats.json", headers={"Authorization": "Bearer café"}
    )

    assert response.status_code == 401


def test_a_serve_token_no_client_could_send_is_refused_at_start(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """HTTP clients, `sop` among them, send header text as Latin-1, so a token
    beyond ASCII would never match and lock every reader out."""
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )

    with pytest.raises(ValueError, match="SOP_SERVE_TOKEN"):
        create_app(service, bearer_token="contraseña", cache_max_age=600)


def test_every_route_needs_the_token(tmp_path: Path, snapshot: StatsSnapshot) -> None:
    """The screen shows the same numbers as the JSON, so it is no less private."""
    service = SnapshotService(
        cache=SnapshotCache(tmp_path, key="example.com"), fetch=lambda: snapshot
    )
    client = create_app(service, bearer_token="serve-secret", cache_max_age=600)
    client = client.test_client()

    for path in ("/v1/stats.json", "/v1/screen.png"):
        assert client.get(path).status_code == 401, path
        authorized = client.get(path, headers={"Authorization": "Bearer serve-secret"})
        assert authorized.status_code == 200, path


@responses.activate
def test_a_reader_the_server_refuses_never_falls_back_to_its_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """A wrong or revoked SOP_SERVE_TOKEN is a setting to fix, not an outage:
    the cache would hide it until someone noticed the numbers had stopped.
    It is not a WordPress.com login either, so a `sop serve` reading from
    that server passes it on as a setting."""
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.lan:5000")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    downstream = build_service(load_config())
    downstream.cache.save(snapshot)

    for status in (401, 403):
        responses.get("http://stats.lan:5000/v1/stats.json", status=status)
        with pytest.raises(ConfigError, match="SOP_SERVE_TOKEN") as refused:
            downstream.get_snapshot(max_age=0)
        assert not isinstance(refused.value, AuthenticationError)
