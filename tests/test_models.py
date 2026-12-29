from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from sop.models import (
    SnapshotFormatError,
    StatsSnapshot,
    TopPost,
    Totals,
    snapshot_from_public_json,
)


def test_public_json_is_root_level_and_reads_back(snapshot: StatsSnapshot) -> None:
    payload = snapshot.to_public_json(now=datetime(2026, 7, 27, 12, 35, 56, tzinfo=UTC))

    assert next(iter(payload)) == "schema"
    assert payload["age_seconds"] == 60
    assert payload["site"]["id"] == 123456789
    assert payload["commerce"]["currency"] == "USD"
    assert payload["commerce"]["series"][1] == {
        "date": "2026-07-26",
        "orders": 9,
        "sales": 371.5,
    }
    assert snapshot_from_public_json(payload) == snapshot
    assert snapshot_from_public_json({**payload, "unknown": None}) == snapshot


def test_the_site_day_and_its_offset_travel_with_the_numbers(
    snapshot: StatsSnapshot,
) -> None:
    # Fetched on the 27th in UTC, already the 28th in Kathmandu.
    kathmandu = replace(
        snapshot,
        fetched_at=datetime(2026, 7, 27, 18, 34, 56, tzinfo=UTC),
        date=date(2026, 7, 28),
        utc_offset=timedelta(hours=5, minutes=45),
        commerce=None,
    )
    payload = kathmandu.to_public_json()
    assert (payload["date"], payload["utc_offset"]) == ("2026-07-28", "+05:45")
    assert payload["fetched_at"] == "2026-07-28T00:19:56+05:45", "the site's clock"
    assert snapshot_from_public_json(payload) == kathmandu
    assert kathmandu.day_ends_at == datetime(2026, 7, 28, 18, 15, tzinfo=UTC)

    west = replace(snapshot, utc_offset=-timedelta(hours=9, minutes=30))
    assert west.to_public_json()["utc_offset"] == "-09:30"
    assert snapshot_from_public_json(west.to_public_json()) == west
    assert snapshot.to_public_json()["fetched_at"] == "2026-07-27T12:34:56Z"


def _posts(row: dict[str, Any]) -> dict[str, Any]:
    return {"today": [row], "7-days": [], "30-days": []}


def test_a_figure_its_source_does_not_count_is_null_not_zero(
    snapshot: StatsSnapshot,
) -> None:
    today = Totals(1842, None, likes=None, comments=None, engaged_minutes=2311.5)
    parsely = replace(
        snapshot,
        source="parsely",
        commerce=None,
        today=today,
        yesterday=today,
        series=[
            replace(point, visitors=None, engaged_minutes=9.5)
            for point in snapshot.series
        ],
        posts={
            "today": [TopPost("Harbour tunnel opens", 412)],
            "7-days": [TopPost("Tides", 1_900)],
            "30-days": [],
        },
    )
    payload = parsely.to_public_json()
    assert payload["today"]["likes"] is None
    assert payload["series"][0]["visitors"] is None
    assert payload["series"][0]["engaged_minutes"] == 9.5
    assert payload["posts"]["7-days"] == [{"title": "Tides", "views": 1_900}]
    assert payload["today"]["engaged_minutes"] == 2311.5
    assert snapshot_from_public_json(payload) == parsely

    # A `sop` from before Parse.ly writes no engaged time and no posts.
    wordpress = snapshot.to_public_json()
    assert wordpress.pop("posts") is None
    for day in (wordpress["today"], wordpress["yesterday"], *wordpress["series"]):
        assert day.pop("engaged_minutes") is None
    assert snapshot_from_public_json(wordpress) == snapshot


def _changed(payload: dict[str, Any], path: tuple[Any, ...], value: object) -> Any:
    changed = json.loads(json.dumps(payload))
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return changed


def test_a_snapshot_that_would_draw_a_lie_is_refused(snapshot: StatsSnapshot) -> None:
    """Another sop serve or a cache is held to the rules the fetch keeps."""
    payload = snapshot.to_public_json()
    for path, value, message in (
        # Schema 1 has no site day, so it is not guessed at.
        (("schema",), 1, "Unsupported snapshot schema 1"),
        (("today", "views"), -1, r"today\.views must not be negative"),
        (("today", "likes"), -1, r"today\.likes must not be negative"),
        (("today", "engaged_minutes"), "9", r"engaged_minutes must be a number"),
        (("series", 1, "visitors"), "9", r"series\[1\]\.visitors must be an integer"),
        # A gap in a chart of visitors would read as a day without any.
        (("series", 1, "visitors"), None, "visitors on some days and not on others"),
        (("today", "visitors"), None, "visitors on some days and not on others"),
        (("today", "engaged_minutes"), 9.5, "engaged_minutes on some days"),
        (("yesterday", "engaged_minutes"), 9.5, "engaged_minutes on some days"),
        (("series", 1, "engaged_minutes"), 9.5, "engaged_minutes on some days"),
        (("posts",), [], "posts must be an object"),
        (("posts",), {"today": []}, r"posts\.7-days must be an array"),
        (("posts",), _posts({"title": None, "views": 1}), r"today\[0\]\.title must"),
        (
            ("posts",),
            _posts({"title": "A", "views": -1}),
            r"today\[0\]\.views must not",
        ),
        (("series", 1, "date"), "2026-07-25", "series has more than one 2026-07-25"),
        (("commerce", "sales"), 10**310, r"commerce\.sales must be a number"),
        (("commerce", "series", 0, "sales"), True, "must be a number"),
        (("commerce", "currency"), "usd", r"commerce\.currency"),
        (("utc_offset",), "+15:00", "utc_offset"),
        (("date",), "28 Jul", "date must be YYYY-MM-DD"),
        # Each of these would print one day's numbers under another's date.
        (("fetched_at",), "2026-07-28T12:34:56+00:00", "on the site's clock"),
        (("series", -1, "date"), "2026-07-28", "series runs past"),
        (("commerce", "series", -1, "date"), "2026-07-28", "must end on date"),
        (("commerce", "orders"), 99, r"commerce\.orders and commerce\.sales must"),
    ):
        with pytest.raises(SnapshotFormatError, match=message):
            snapshot_from_public_json(_changed(payload, path, value))
