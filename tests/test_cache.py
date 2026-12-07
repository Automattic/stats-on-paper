from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sop.cache import SnapshotCache
from sop.client import AuthenticationError, ResponseError, TransientClientError
from sop.config import load_config
from sop.models import StatsSnapshot
from sop.service import (
    ApiShapeError,
    SnapshotService,
    SnapshotUnavailable,
    build_service,
    cache_key,
)


def test_fresh_cache_is_reused_and_stale_cache_is_replaced(
    tmp_path: object, snapshot: object
) -> None:
    cache = SnapshotCache(tmp_path, key="example.com")
    current = datetime.now(UTC)
    cache.save(replace(snapshot, fetched_at=current))
    calls = 0

    def fetch() -> object:
        nonlocal calls
        calls += 1
        return replace(snapshot, fetched_at=datetime.now(UTC))

    service = SnapshotService(cache=cache, fetch=fetch)

    assert service.get_snapshot(max_age=60).fetched_at == current
    assert calls == 0

    cache.save(replace(snapshot, fetched_at=current - timedelta(hours=1)))
    fresh = service.get_snapshot(max_age=60)

    assert calls == 1
    assert fresh.fetched_at > current - timedelta(hours=1)
    assert cache.load() == fresh


def test_a_snapshot_from_before_the_sites_midnight_is_not_reused_after_it(
    snapshot: object,
) -> None:
    """Fetched at 23:50 in Madrid, a snapshot holds the day that just ended.
    At 00:10 it must not be drawn under TODAY, however young it is."""
    madrid = ZoneInfo("Europe/Madrid")
    cached = replace(snapshot, fetched_at=datetime(2026, 12, 7, 23, 50, tzinfo=madrid))
    before = datetime(2026, 12, 7, 23, 59, tzinfo=madrid)
    after = datetime(2026, 12, 8, 0, 10, tzinfo=madrid)

    assert SnapshotCache.is_fresh(cached, max_age=3600, timezone=madrid, now=before)
    assert not SnapshotCache.is_fresh(cached, max_age=3600, timezone=madrid, now=after)
    assert SnapshotCache.is_fresh(cached, max_age=3600, timezone=UTC, now=after), (
        "in UTC both times are still 7 December"
    )


def test_fetch_failures_return_stale_without_changing_timestamp(
    tmp_path: object, snapshot: object, caplog: pytest.LogCaptureFixture
) -> None:
    """Offline, rate limited, or a changed API shape: the last good snapshot
    is shown with its original time, so the panel reports an honest age. The
    reason is logged, so a scheduled job's log says why the numbers are old."""
    cache = SnapshotCache(tmp_path, key="example.com")
    old_timestamp = datetime.now(UTC) - timedelta(days=1)
    cache.save(replace(snapshot, fetched_at=old_timestamp))

    for error in (
        TransientClientError("offline"),
        ResponseError("rate limited", status_code=429),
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


def test_authentication_failure_never_hides_behind_cache(
    tmp_path: object, snapshot: object
) -> None:
    cache = SnapshotCache(tmp_path, key="example.com")
    cache.save(snapshot)

    def unauthorized() -> object:
        raise AuthenticationError("bad token")

    with pytest.raises(AuthenticationError):
        SnapshotService(cache=cache, fetch=unauthorized).get_snapshot(max_age=0)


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

    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_TZ", "Europe/Madrid")
    paths = set()
    for url in ("https://a.example", "https://b.example"):
        monkeypatch.setenv("SOP_SOURCE_URL", url)
        service = build_service(load_config())
        assert service.timezone == ZoneInfo("Europe/Madrid"), "the site's day"
        paths.add(service.cache.path)
    assert len(paths) == 2
    assert all(path.parent == tmp_path for path in paths)


def test_a_client_may_keep_a_snapshot_only_for_what_is_left_of_its_life(
    snapshot: object,
) -> None:
    """What `sop serve` tells a client to cache: the rest of the snapshot's
    life, never a fresh interval, and never past the site's midnight."""
    madrid = ZoneInfo("Europe/Madrid")
    cached = replace(snapshot, fetched_at=datetime(2026, 12, 7, 12, 0, tzinfo=madrid))

    def left(now: datetime) -> float:
        return SnapshotCache.seconds_fresh(
            cached, max_age=3600, timezone=madrid, now=now
        )

    assert left(datetime(2026, 12, 7, 12, 59, 59, tzinfo=madrid)) == 1
    assert left(datetime(2026, 12, 7, 13, 0, 1, tzinfo=madrid)) == 0

    late = replace(cached, fetched_at=datetime(2026, 12, 7, 23, 50, tzinfo=madrid))
    seconds = SnapshotCache.seconds_fresh(
        late,
        max_age=3600,
        timezone=madrid,
        now=datetime(2026, 12, 7, 23, 55, tzinfo=madrid),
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


def test_numbers_fetched_are_shown_even_when_the_cache_cannot_be_written(
    tmp_path: Path, snapshot: StatsSnapshot, caplog: pytest.LogCaptureFixture
) -> None:
    """A full SD card or a read-only cache folder must not cost the panel the
    numbers it just fetched; the log says the cache was not saved."""
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the cache folder should be")
    service = SnapshotService(
        cache=SnapshotCache(blocked, key="example.com"), fetch=lambda: snapshot
    )

    with caplog.at_level(logging.WARNING):
        assert service.get_snapshot(max_age=0) == snapshot

    assert "not-a-folder" in caplog.text


def test_a_snapshot_dated_in_the_future_is_never_fresh(snapshot: StatsSnapshot) -> None:
    """A clock that was ahead when the snapshot was saved, such as a Pi's
    before its time is set, must not keep that snapshot fresh for hours."""
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    ahead = replace(snapshot, fetched_at=now + timedelta(minutes=30))

    assert not SnapshotCache.is_fresh(ahead, max_age=3600, timezone=UTC, now=now)
