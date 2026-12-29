from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from sop.cache import CacheError, SnapshotCache
from sop.client import AuthenticationError, ResponseError, TransientClientError
from sop.config import ConfigError, load_config
from sop.models import StatsSnapshot
from sop.service import (
    ApiShapeError,
    SnapshotService,
    SnapshotUnavailable,
    build_service,
    cache_key,
)

# Madrid's clock in December: an hour ahead of UTC.
MADRID = timezone(timedelta(hours=1))


def failing(error: Exception) -> Callable[[], StatsSnapshot]:
    def fetch() -> StatsSnapshot:
        raise error

    return fetch


def test_fresh_cache_is_reused_and_stale_cache_is_replaced(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    cache = SnapshotCache(tmp_path, key="example.com")

    def fetched(at: datetime) -> StatsSnapshot:
        return replace(snapshot, fetched_at=at, date=at.date(), commerce=None)

    current = datetime.now(UTC)
    cache.save(fetched(current))
    calls = 0

    def fetch() -> StatsSnapshot:
        nonlocal calls
        calls += 1
        return fetched(datetime.now(UTC))

    service = SnapshotService(cache=cache, fetch=fetch)
    assert service.get_snapshot(max_age=60).fetched_at == current
    assert calls == 0

    cache.save(fetched(current - timedelta(hours=1)))
    fresh = service.get_snapshot(max_age=60)
    assert calls == 1
    assert cache.load() == fresh

    # However young, one with fewer days than the screen adds up is replaced.
    cache.save(replace(fetched(datetime.now(UTC)), series=snapshot.series[-2:]))
    longer = SnapshotService(cache=cache, fetch=fetch, days=3)
    assert longer.get_snapshot(max_age=60).series == snapshot.series
    assert calls == 2
    longer.get_snapshot(max_age=60)
    assert calls == 2


def test_freshness_ends_with_max_age_or_the_sites_midnight(
    snapshot: StatsSnapshot,
) -> None:
    """At 00:10 a snapshot fetched at 23:50 holds the day before, however young."""
    noon = replace(
        snapshot,
        fetched_at=datetime(2026, 12, 7, 12, 0, tzinfo=MADRID),
        date=date(2026, 12, 7),
        utc_offset=timedelta(hours=1),
    )
    late = replace(noon, fetched_at=datetime(2026, 12, 7, 23, 50, tzinfo=MADRID))

    def left(cached: StatsSnapshot, now: datetime) -> float:
        return SnapshotCache.seconds_fresh(cached, max_age=3600, now=now)

    assert left(noon, datetime(2026, 12, 7, 12, 59, 59, tzinfo=MADRID)) == 1
    assert left(noon, datetime(2026, 12, 7, 13, 0, 1, tzinfo=MADRID)) == 0
    assert left(late, datetime(2026, 12, 7, 23, 55, tzinfo=MADRID)) == 5 * 60
    assert not SnapshotCache.is_fresh(
        late, max_age=3600, now=datetime(2026, 12, 8, 0, 10, tzinfo=MADRID)
    )
    assert SnapshotCache.is_fresh(
        replace(late, utc_offset=timedelta(0)),
        max_age=3600,
        now=datetime(2026, 12, 8, 0, 10, tzinfo=MADRID),
    ), "at UTC both times are still 7 December"
    # A clock that was ahead when the snapshot was saved, such as a Pi's
    # before its time is set, must not keep it fresh.
    assert not SnapshotCache.is_fresh(
        noon, max_age=3600, now=datetime(2026, 12, 7, 11, 30, tzinfo=MADRID)
    )


def test_a_failed_fetch_shows_the_cache_unless_someone_must_act(
    tmp_path: Path, snapshot: StatsSnapshot, caplog: pytest.LogCaptureFixture
) -> None:
    """The cache keeps its own time; a dead login or a setting to fix is raised."""
    cache = SnapshotCache(tmp_path, key="example.com")
    cache.save(snapshot)

    for error in (
        TransientClientError("offline"),
        ResponseError("rate limited"),
        ApiShapeError("stats/summary views must not be negative."),
    ):
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            result = SnapshotService(cache=cache, fetch=failing(error)).get_snapshot()

        assert result.fetched_at == snapshot.fetched_at
        assert str(error) in caplog.text, "the schedule's log says why"

    for error in (AuthenticationError("bad token"), ConfigError("Set SOP_VIEW.")):
        with pytest.raises(type(error)):
            SnapshotService(cache=cache, fetch=failing(error)).get_snapshot()


def test_an_unreadable_cache_is_replaced_and_an_unwritable_one_fails(
    tmp_path: Path, snapshot: StatsSnapshot, caplog: pytest.LogCaptureFixture
) -> None:
    """A damaged cache never stops a command; an unwritable one names its path."""
    cache = SnapshotCache(tmp_path, key="example.com")
    cache.path.write_text('{"schema": 1}', encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        assert SnapshotService(cache=cache, fetch=lambda: snapshot).get_snapshot()
    assert cache.load() == snapshot
    assert "Ignoring unreadable snapshot cache" in caplog.text

    cache.path.write_text("{not json", encoding="utf-8")
    offline = failing(TransientClientError("offline"))
    with pytest.raises(SnapshotUnavailable):
        SnapshotService(cache=cache, fetch=offline).get_snapshot()

    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the cache folder should be")
    unwritable = SnapshotCache(blocked, key="example.com")
    with pytest.raises(CacheError, match="not-a-folder"):
        SnapshotService(cache=unwritable, fetch=lambda: snapshot).get_snapshot()


def test_the_cache_is_named_after_where_the_numbers_come_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed first fetch never answers with another site's or screen's numbers."""
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_SOURCE", "direct")
    monkeypatch.setenv("WPCOM_SITE", "Example.COM")
    assert cache_key(load_config()) == "example.com", "a person can find it"
    monkeypatch.setenv("SOP_VIEW", "commerce")
    assert cache_key(load_config()) == "example.com+store"
    monkeypatch.setenv("WPCOM_SITE", "example.com+store")
    monkeypatch.setenv("SOP_VIEW", "stats")
    assert cache_key(load_config()) != "example.com+store", "no site takes it"

    # A file name cannot hold é or è, so both would otherwise be caf_.example.
    keys = set()
    for site in ("café.example", "cafè.example"):
        monkeypatch.setenv("WPCOM_SITE", site)
        config = load_config()
        keys.add((cache_key(config), config.token_path))
    assert len(keys) == 2

    monkeypatch.setenv("SOP_SOURCE", "url")
    paths = set()
    for url in ("https://a.example", "https://b.example"):
        monkeypatch.setenv("SOP_SOURCE_URL", url)
        paths.add(build_service(load_config()).cache.path)
    assert len(paths) == 2


def test_a_serve_token_never_crosses_the_internet_in_plain_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Plain http stays allowed on this network; a name with no dot may leave it."""
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SERVE_TOKEN", "not-for-the-internet")
    for refused in (
        "http://stats.example.com",
        "http://8.8.8.8:5000",
        "http://laptop:5000",
    ):
        monkeypatch.setenv("SOP_SOURCE_URL", refused)
        with pytest.raises(ConfigError, match="https://") as caught:
            build_service(load_config())
        assert "not-for-the-internet" not in str(caught.value)

    for allowed in (
        "https://stats.example.com",
        "http://localhost:5000",
        "http://127.0.0.1:5000",
        "http://192.168.1.20:5000",
        "http://[fe80::1]:5000",
        "http://100.101.102.103:5000",
        "http://laptop.local:5000",
    ):
        monkeypatch.setenv("SOP_SOURCE_URL", allowed)
        build_service(load_config())

    monkeypatch.delenv("SOP_SERVE_TOKEN")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.example.com")
    build_service(load_config())
