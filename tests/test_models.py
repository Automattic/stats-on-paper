from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from sop.models import SnapshotFormatError, StatsSnapshot, snapshot_from_public_json


def test_public_json_has_root_keys_and_truthful_age(snapshot: object) -> None:
    now = datetime(2026, 7, 27, 12, 35, 56, tzinfo=UTC)
    payload = snapshot.to_public_json(now=now)

    assert next(iter(payload)) == "schema"
    assert payload["age_seconds"] == 60
    assert "data" not in payload
    assert payload["site"]["id"] == 123456789

    restored = snapshot_from_public_json(payload)
    assert restored == snapshot

    # A reader ignores keys it does not know.
    assert snapshot_from_public_json({**payload, "all_time": None}) == restored


def test_the_site_day_and_its_offset_travel_with_the_numbers(
    snapshot: StatsSnapshot,
) -> None:
    """A reader must know which of the site's days `today` is, and when that
    day ends, without a setting of its own."""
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
    # On the site's clock, so a TRMNL template can print it as it is.
    assert payload["fetched_at"] == "2026-07-28T00:19:56+05:45"
    assert snapshot_from_public_json(payload) == kathmandu
    assert kathmandu.day_ends_at == datetime(2026, 7, 28, 18, 15, tzinfo=UTC)

    west = replace(snapshot, utc_offset=-timedelta(hours=9, minutes=30))
    assert west.to_public_json()["utc_offset"] == "-09:30"
    assert snapshot_from_public_json(west.to_public_json()) == west

    for wrong in ("2", 2, "+2:00", "+15:00", "+05:75", "UTC", None):
        with pytest.raises(SnapshotFormatError, match="utc_offset"):
            snapshot_from_public_json({**payload, "utc_offset": wrong})
    with pytest.raises(SnapshotFormatError, match="date must be YYYY-MM-DD"):
        snapshot_from_public_json({**payload, "date": "28 Jul"})


def test_a_snapshot_whose_days_disagree_is_refused(snapshot: StatsSnapshot) -> None:
    """The footer dates the figures by the fetch time on the site's clock, and
    the store screen reads today's sales from the chart's last day. A cache
    or another sop serve that disagrees with itself would print one day's
    numbers under another's date, so it is refused, as the fetch refuses it."""
    payload = snapshot.to_public_json()
    for path, value in (
        (("fetched_at",), "2026-07-28T12:34:56+00:00"),
        (("date",), "2026-07-26"),
        (("series", -1, "date"), "2026-07-28"),
        (("commerce", "series", -1, "date"), "2026-07-28"),
    ):
        wrong = json.loads(json.dumps(payload))
        target = wrong
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        with pytest.raises(SnapshotFormatError):
            snapshot_from_public_json(wrong)


def test_a_cached_sales_total_too_large_to_draw_is_refused(
    snapshot: StatsSnapshot,
) -> None:
    """A cache the current build cannot read is replaced by the next fetch;
    one that crashed the reader instead would block that fetch for good."""
    payload = snapshot.to_public_json()
    payload["commerce"]["sales"] = 10**310
    with pytest.raises(SnapshotFormatError, match=r"commerce\.sales must be a number"):
        snapshot_from_public_json(payload)


def test_unknown_schema_fails_loudly(snapshot: object) -> None:
    """A schema-1 snapshot has no site day, so it is refused, not guessed at."""
    payload = snapshot.to_public_json()
    for schema in (1, 3):
        payload["schema"] = schema
        with pytest.raises(
            SnapshotFormatError, match=f"Unsupported snapshot schema {schema}"
        ):
            snapshot_from_public_json(payload)


def test_negative_counts_are_rejected_at_the_boundary(snapshot: object) -> None:
    """A count is a magnitude; a negative one means the payload is wrong.

    Letting it through would have the renderer clamp it to zero and draw a
    corrupt day as a quiet one.
    """
    payload = snapshot.to_public_json()
    payload["today"]["views"] = -1
    with pytest.raises(SnapshotFormatError, match=r"today\.views must not be negative"):
        snapshot_from_public_json(payload)

    payload = snapshot.to_public_json()
    payload["series"][1]["visitors"] = -5
    with pytest.raises(
        SnapshotFormatError, match=r"series\[1\].visitors must not be negative"
    ):
        snapshot_from_public_json(payload)


def test_commerce_today_must_agree_with_the_series(snapshot: object) -> None:
    """Two representations of today's orders must not contradict each other.

    The large view labels `orders` as today while the chart's last bar comes
    from the series; a payload where they disagree is corrupt, not renderable.
    """
    payload = snapshot.to_public_json()
    payload["commerce"]["orders"] = 99

    with pytest.raises(SnapshotFormatError, match=r"commerce\.orders must equal"):
        snapshot_from_public_json(payload)

    payload = snapshot.to_public_json()
    payload["commerce"]["sales"] = 1.5

    with pytest.raises(SnapshotFormatError, match=r"commerce\.sales must equal"):
        snapshot_from_public_json(payload)


def test_sales_are_an_amount_in_a_named_currency(snapshot: StatsSnapshot) -> None:
    """Sales travel as a number with the currency they are counted in, so a
    reader never has to guess what a figure is worth."""
    payload = snapshot.to_public_json()
    assert payload["commerce"]["sales"] == 546.0
    assert payload["commerce"]["currency"] == "USD"
    assert payload["commerce"]["series"][1] == {
        "date": "2026-07-26",
        "orders": 9,
        "sales": 371.5,
    }

    for wrong, problem in (
        (-1, "must not be negative"),
        ("546", "must be a number"),
        (True, "must be a number"),
    ):
        broken = snapshot.to_public_json()
        broken["commerce"]["series"][0]["sales"] = wrong
        with pytest.raises(
            SnapshotFormatError, match=rf"commerce\.series\[0\]\.sales {problem}"
        ):
            snapshot_from_public_json(broken)

    for code in ("usd", "$", "US", None):
        broken = snapshot.to_public_json()
        broken["commerce"]["currency"] = code
        with pytest.raises(SnapshotFormatError, match=r"commerce\.currency"):
            snapshot_from_public_json(broken)


def test_a_day_may_appear_only_once(snapshot: object) -> None:
    """A repeated date would be drawn as two days and counted as two."""
    payload = snapshot.to_public_json()
    payload["series"][1]["date"] = payload["series"][0]["date"]

    with pytest.raises(
        SnapshotFormatError, match="series has more than one 2026-07-25"
    ):
        snapshot_from_public_json(payload)

    orders = snapshot.to_public_json()
    orders["commerce"]["series"][1]["date"] = orders["commerce"]["series"][0]["date"]

    with pytest.raises(
        SnapshotFormatError, match=r"commerce\.series has more than one"
    ):
        snapshot_from_public_json(orders)
