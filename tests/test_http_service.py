from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import responses
from flask.testing import FlaskClient

from sop.cache import SnapshotCache
from sop.client import AuthenticationError
from sop.config import ConfigError, load_config
from sop.http_service import create_app
from sop.models import DayPoint, StatsSnapshot
from sop.render.layout import UnsupportedView
from sop.service import SnapshotService, build_service


def serve(
    tmp_path: Path, fetch: Callable[[], StatsSnapshot], **options: Any
) -> FlaskClient:
    cache = SnapshotCache(tmp_path, key="example.com")
    service = SnapshotService(cache=cache, fetch=fetch)
    options.setdefault("bearer_token", None)
    return create_app(service, cache_max_age=600, **options).test_client()


def test_every_route_needs_the_exact_token(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """The screen shows the same numbers as the JSON, so it is no less private."""
    client = serve(tmp_path, lambda: snapshot, bearer_token="serve-secret")
    token = {"Authorization": "Bearer serve-secret"}

    for path in ("/v1/stats.json", "/v1/screen.png"):
        assert client.get(path).status_code == 401, path
        # Any caller can send any header; a non-ASCII one is a 401, not a 500.
        odd = client.get(path, headers={"Authorization": "Bearer café"})
        assert odd.status_code == 401, path
        assert client.get(path, headers=token).status_code == 200, path
    stats = client.get("/v1/stats.json", headers=token)
    assert stats.data.startswith(b'{"schema":2,')

    # HTTP clients send header text as Latin-1, so this could never match.
    with pytest.raises(ValueError, match="SOP_SERVE_TOKEN"):
        serve(tmp_path, lambda: snapshot, bearer_token="contraseña")


def test_without_a_token_only_this_computer_may_ask(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """Without a token, sop serve listens on localhost only. A web page that
    points its own name at 127.0.0.1 (DNS rebinding) reaches the port too,
    but asks for its own name, so a request must name this computer."""
    client = serve(tmp_path, lambda: snapshot)

    for path in ("/v1/stats.json", "/v1/screen.png"):
        for host in ("localhost:5000", "127.0.0.1:5000", "[::1]:5000", "LocalHost"):
            assert client.get(path, headers={"Host": host}).status_code == 200, host
        for host in ("rebind.example:5000", "localhost.rebind.example", "[::2]"):
            answer = client.get(path, headers={"Host": host})
            assert answer.status_code == 400, host
            assert answer.json == {"error": "unknown_host"}

    # A token holder may come through a proxy under any name.
    guarded = serve(tmp_path, lambda: snapshot, bearer_token="serve-secret")
    proxied = guarded.get(
        "/v1/stats.json",
        headers={"Host": "stats.example", "Authorization": "Bearer serve-secret"},
    )
    assert proxied.status_code == 200


def test_the_screen_is_the_panels_own_png_with_an_etag(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """The route, `sop render`, and `sop push` share one encoder."""
    snapshot = replace(
        snapshot,
        series=[
            DayPoint(snapshot.date - timedelta(days=ago), views=200, visitors=100)
            for ago in range(8, -1, -1)
        ],
    )
    client = serve(tmp_path, lambda: snapshot)

    response = client.get("/v1/screen.png?panel=trmnl-bwry")
    assert response.mimetype == "image/png"
    assert (response.data[24], response.data[25]) == (2, 3), "2-bit palette PNG"
    unchanged = client.get(
        "/v1/screen.png?panel=trmnl-bwry",
        headers={"If-None-Match": response.headers["ETag"]},
    )
    assert (unchanged.status_code, unchanged.data) == (304, b"")
    store = client.get("/v1/screen.png?panel=trmnl-bwry&view=commerce")
    assert store.status_code == 200
    assert store.data != response.data

    week = client.get("/v1/screen.png?panel=trmnl-bwry&period=7-days")
    assert week.status_code == 200 and week.data != response.data
    weekly = serve(tmp_path, lambda: snapshot, default_period="7-days")
    assert weekly.get("/v1/screen.png?panel=trmnl-bwry").data == week.data

    assert client.get("/v1/screen.png?period=week").status_code == 400
    assert client.get("/v1/screen.png?period=30-days").status_code == 400
    assert client.get("/v1/screen.png?panel=unknown").status_code == 400
    assert client.get("/v1/screen.png?view=nope").status_code == 400
    # A typo in SOP_VIEW stops the server starting, not every request.
    with pytest.raises(UnsupportedView, match="Unknown view 'nope'"):
        serve(tmp_path, lambda: snapshot, default_view="nope")


def test_a_client_keeps_an_answer_only_while_its_snapshot_is_fresh(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """Not a whole interval more, and an outage's fallback not at all."""
    now = datetime.now(UTC)
    # Noon on the site's clock, so the test never straddles its midnight.
    site_noon = timedelta(hours=12 - now.hour)
    SnapshotCache(tmp_path, key="example.com").save(
        replace(
            snapshot,
            fetched_at=now - timedelta(seconds=590),
            date=now.astimezone(timezone(site_noon)).date(),
            utc_offset=site_noon,
            commerce=None,
        )
    )

    def no_fetch() -> StatsSnapshot:
        raise AssertionError("the cached snapshot is still fresh")

    max_age = serve(tmp_path, no_fetch).get("/v1/stats.json").cache_control.max_age
    assert max_age is not None
    assert 0 < max_age <= 10

    # The fixture's numbers are months old.
    old = serve(tmp_path / "old", lambda: snapshot)
    for path in ("/v1/stats.json", "/v1/screen.png?panel=trmnl"):
        assert old.get(path).headers["Cache-Control"] == "private, max-age=0"


@responses.activate
def test_what_stops_a_server_stops_its_readers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    snapshot: StatsSnapshot,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A dead login, a setting to fix or a refused token never hides in a cache."""
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.lan:5000")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    reader = build_service(load_config())
    reader.cache.save(snapshot)

    for upstream_error, message in (
        (AuthenticationError("Rejected the token (401)."), r"sop login.*restart"),
        (ConfigError("Refused it for orders. Set SOP_VIEW."), "sop check"),
    ):

        def fetch(error: Exception = upstream_error) -> StatsSnapshot:
            raise error

        server = serve(tmp_path / "up", fetch)
        assert server.get("/v1/screen.png").status_code == 502
        answer = server.get("/v1/stats.json")
        assert answer.status_code == 502
        assert str(upstream_error) in caplog.text, "the server's log says why"

        responses.get(
            "http://stats.lan:5000/v1/stats.json", status=502, body=answer.data
        )
        with pytest.raises(type(upstream_error), match=message):
            reader.get_snapshot()
    assert "restart `sop serve`" in caplog.text

    # A refused SOP_SERVE_TOKEN is a setting, not a WordPress.com login, so a
    # `sop serve` reading from that server passes it on as a setting.
    for status in (401, 403):
        responses.get("http://stats.lan:5000/v1/stats.json", status=status)
        with pytest.raises(ConfigError, match="SOP_SERVE_TOKEN") as refused:
            reader.get_snapshot()
        assert not isinstance(refused.value, AuthenticationError)
