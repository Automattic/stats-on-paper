from __future__ import annotations

import json
import logging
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


def test_fresh_cache_is_reused_and_stale_cache_is_replaced(
    tmp_path: object, snapshot: object
) -> None:
    cache = SnapshotCache(tmp_path, key="example.com")

    def fetched(at: datetime) -> object:
        # A traffic snapshot of the day `at` falls on: the fixture's sales
        # chart ends on its own day.
        return replace(snapshot, fetched_at=at, date=at.date(), commerce=None)

    current = datetime.now(UTC)
    cache.save(fetched(current))
    calls = 0

    def fetch() -> object:
        nonlocal calls
        calls += 1
        return fetched(datetime.now(UTC))

    service = SnapshotService(cache=cache, fetch=fetch)

    assert service.get_snapshot(max_age=60).fetched_at == current
    assert calls == 0

    cache.save(fetched(current - timedelta(hours=1)))
    fresh = service.get_snapshot(max_age=60)

    assert calls == 1
    assert fresh.fetched_at > current - timedelta(hours=1)
    assert cache.load() == fresh


def test_a_snapshot_from_before_the_sites_midnight_is_not_reused_after_it(
    snapshot: object,
) -> None:
    """Fetched at 23:50 in Madrid, a snapshot holds the day that just ended.
    At 00:10 it must not be drawn as the new day's, however young it is. The
    snapshot's own offset says when that is."""
    cached = replace(
        snapshot,
        fetched_at=datetime(2026, 12, 7, 23, 50, tzinfo=MADRID),
        date=date(2026, 12, 7),
        utc_offset=timedelta(hours=1),
    )
    before = datetime(2026, 12, 7, 23, 59, tzinfo=MADRID)
    after = datetime(2026, 12, 8, 0, 10, tzinfo=MADRID)

    assert SnapshotCache.is_fresh(cached, max_age=3600, now=before)
    assert not SnapshotCache.is_fresh(cached, max_age=3600, now=after)
    assert SnapshotCache.is_fresh(
        replace(cached, utc_offset=timedelta(0)), max_age=3600, now=after
    ), "at UTC both times are still 7 December"


def test_fetch_failures_return_stale_without_changing_timestamp(
    tmp_path: object, snapshot: object, caplog: pytest.LogCaptureFixture
) -> None:
    """Offline, rate limited, or a changed API shape: the last good snapshot
    is shown with its original time, so the panel reports an honest age. The
    reason is logged, so a scheduled job's log says why the numbers are old."""
    cache = SnapshotCache(tmp_path, key="example.com")
    # The fixture was fetched months ago, on the day it covers.
    old_timestamp = snapshot.fetched_at
    cache.save(snapshot)

    for error in (
        TransientClientError("offline"),
        ResponseError("rate limited"),
        ApiShapeError("stats/summary views must not be negative."),
    ):

        def failing(error: Exception = error) -> object:
            raise error

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            result = SnapshotService(cache=cache, fetch=failing).get_snapshot(max_age=0)

        assert result.fetched_at == old_timestamp, type(error).__name__
        assert result.to_public_json()["age_seconds"] > 0
        assert str(error) in caplog.text, type(error).__name__


def test_a_login_or_setting_to_fix_never_hides_behind_cache(
    tmp_path: object, snapshot: object
) -> None:
    """A dead login, or an answer such as "this site has no store", holds
    until someone changes something: an old frame would only hide it."""
    cache = SnapshotCache(tmp_path, key="example.com")
    cache.save(snapshot)

    for error in (
        AuthenticationError("bad token"),
        ConfigError("Set SOP_COMMERCE=false."),
    ):

        def failing(error: Exception = error) -> object:
            raise error

        with pytest.raises(type(error)):
            SnapshotService(cache=cache, fetch=failing).get_snapshot(max_age=0)


def test_corrupt_cache_does_not_block_a_fresh_fetch(
    tmp_path: object, snapshot: object, caplog: pytest.LogCaptureFixture
) -> None:
    """A cache written by an older build, or damaged on disk, must never
    brick every command."""
    cache = SnapshotCache(tmp_path, key="example.com")
    stale = snapshot.to_public_json()
    stale["today"]["views"] = -1

    for damaged in (json.dumps(stale).encode("utf-8"), b'{"schema": 1, "\xff"}'):
        cache.path.write_bytes(damaged)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            result = SnapshotService(cache=cache, fetch=lambda: snapshot).get_snapshot(
                max_age=0
            )

        assert result == snapshot
        assert cache.load() == snapshot, "the bad file is replaced, not kept"
        assert "cache" in caplog.text.lower()


def test_corrupt_cache_with_failed_fetch_is_unavailable(
    tmp_path: object, snapshot: object
) -> None:
    cache = SnapshotCache(tmp_path, key="example.com")
    cache.path.write_text("{not json", encoding="utf-8")

    def offline() -> object:
        raise TransientClientError("offline")

    with pytest.raises(SnapshotUnavailable):
        SnapshotService(cache=cache, fetch=offline).get_snapshot(max_age=0)


def test_a_site_never_answers_from_another_sites_cache(
    tmp_path: object, snapshot: object
) -> None:
    """Switching sites with a failing first fetch must not show, or push to a
    TRMNL, the previous site's numbers."""
    SnapshotCache(tmp_path, key="a.example").save(snapshot)

    def offline() -> object:
        raise TransientClientError("offline")

    other = SnapshotCache(tmp_path, key="b.example")
    with pytest.raises(SnapshotUnavailable):
        SnapshotService(cache=other, fetch=offline).get_snapshot(max_age=0)


def test_the_cache_is_named_after_where_the_numbers_come_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_SOURCE", "direct")
    monkeypatch.setenv("WPCOM_SITE", "Example.COM")
    direct = cache_key(load_config())
    monkeypatch.setenv("WPCOM_SITE", "other.example")
    assert cache_key(load_config()) != direct
    assert direct == "example.com", "readable, so a person can find the file"

    # A store's sales stay out of a traffic setup's answers, even cached, and
    # a store's fallback always has its sales.
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.setenv("SOP_COMMERCE", "true")
    assert cache_key(load_config()) == "example.com+store"
    monkeypatch.setenv("WPCOM_SITE", "example.com+store")
    monkeypatch.setenv("SOP_COMMERCE", "false")
    assert cache_key(load_config()) != "example.com+store", "no name can take it"

    monkeypatch.setenv("SOP_SOURCE", "url")
    paths = set()
    for url in ("https://a.example", "https://b.example"):
        monkeypatch.setenv("SOP_SOURCE_URL", url)
        paths.add(build_service(load_config()).cache.path)
    assert len(paths) == 2
    assert all(path.parent == tmp_path for path in paths)


def test_a_client_may_keep_a_snapshot_only_for_what_is_left_of_its_life(
    snapshot: object,
) -> None:
    """What `sop serve` tells a client to cache: the rest of the snapshot's
    life, never a fresh interval, and never past the site's midnight."""
    cached = replace(
        snapshot,
        fetched_at=datetime(2026, 12, 7, 12, 0, tzinfo=MADRID),
        date=date(2026, 12, 7),
        utc_offset=timedelta(hours=1),
    )

    def left(now: datetime) -> float:
        return SnapshotCache.seconds_fresh(cached, max_age=3600, now=now)

    assert left(datetime(2026, 12, 7, 12, 59, 59, tzinfo=MADRID)) == 1
    assert left(datetime(2026, 12, 7, 13, 0, 1, tzinfo=MADRID)) == 0

    late = replace(cached, fetched_at=datetime(2026, 12, 7, 23, 50, tzinfo=MADRID))
    seconds = SnapshotCache.seconds_fresh(
        late, max_age=3600, now=datetime(2026, 12, 7, 23, 55, tzinfo=MADRID)
    )
    assert seconds == 5 * 60, "five minutes to the site's midnight, not 55 to the hour"


def test_two_sites_whose_names_differ_only_in_accents_keep_apart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    """A file name cannot hold é or è, so both used to become `caf_.example`:
    one site's cache, and its login, answered for the other."""
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_SOURCE", "direct")
    keys = set()
    for site in ("café.example", "cafè.example"):
        monkeypatch.setenv("WPCOM_SITE", site)
        config = load_config()
        keys.add((cache_key(config), config.token_path))
    assert len(keys) == 2
    assert all(key.startswith("caf_.example-") for key, _ in keys), "still readable"


def test_a_cache_that_cannot_be_written_fails_the_command(
    tmp_path: Path, snapshot: StatsSnapshot
) -> None:
    """A full SD card or a read-only cache folder is reported at once, naming
    the path, rather than leaving every later run without a fallback."""
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the cache folder should be")
    service = SnapshotService(
        cache=SnapshotCache(blocked, key="example.com"), fetch=lambda: snapshot
    )

    with pytest.raises(CacheError, match="not-a-folder"):
        service.get_snapshot(max_age=0)


def test_a_snapshot_dated_in_the_future_is_never_fresh(snapshot: StatsSnapshot) -> None:
    """A clock that was ahead when the snapshot was saved, such as a Pi's
    before its time is set, must not keep that snapshot fresh for hours. The
    snapshot's day is still open, so only its time in the future can make it
    stale."""
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    ahead = replace(
        snapshot,
        fetched_at=now + timedelta(minutes=30),
        date=date(2026, 12, 7),
        utc_offset=timedelta(0),
    )
    assert now < ahead.day_ends_at

    assert not SnapshotCache.is_fresh(ahead, max_age=3600, now=now)


def test_a_serve_token_never_crosses_the_internet_in_plain_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    """SOP_SERVE_TOKEN travels in a header. Over http:// to an address on the
    internet anyone on the way can read it, so that is refused before any
    request; on this network, as the README's laptop-and-Pi setup has it,
    plain http stays allowed. A name with no dot is not enough: the system
    may add its search domain and reach a public address."""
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
