"""Stable data models at the I/O-to-rendering seam."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any, TypeGuard

SCHEMA = 2


class SnapshotFormatError(ValueError):
    """A snapshot JSON object does not match schema 2."""


@dataclass(frozen=True)
class Totals:
    views: int
    visitors: int
    likes: int
    comments: int


@dataclass(frozen=True)
class DayPoint:
    date: date
    views: int
    visitors: int


@dataclass(frozen=True)
class SiteRef:
    id: int | None
    name: str
    url: str


@dataclass(frozen=True)
class DayOrders:
    date: date
    orders: int
    # What the day's orders came to in the store's currency, with tax and
    # shipping, before any refund.
    sales: float


@dataclass(frozen=True)
class Commerce:
    """Store orders: today's count and sales, the currency the sales are
    counted in, and the daily series behind them.

    `orders` and `sales` are today's figures and equal the last row of
    `series` whenever the series is present. The TRMNL templates read
    `orders` from the wire.
    """

    orders: int
    sales: float
    currency: str
    series: list[DayOrders]


@dataclass(frozen=True)
class StatsSnapshot:
    schema: int
    site: SiteRef
    fetched_at: datetime
    # The site's day that `today` covers, as WordPress.com named it, and the
    # UTC offset it counts the site's days in.
    date: date
    utc_offset: timedelta
    today: Totals
    yesterday: Totals
    series: list[DayPoint]
    commerce: Commerce | None
    source: str

    @property
    def day_ends_at(self) -> datetime:
        """The site's midnight after `date`, when `today` stops being today."""

        return datetime.combine(
            self.date + timedelta(days=1), time(), tzinfo=timezone(self.utc_offset)
        )

    @property
    def site_fetched_at(self) -> datetime:
        """`fetched_at` on the site's clock, the one its days are counted in."""

        return self.fetched_at.astimezone(timezone(self.utc_offset))

    def to_public_json(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Return the root-level TRMNL wire contract."""

        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        fetched_at = self.fetched_at.astimezone(UTC)
        age_seconds = max(
            0,
            int((current.astimezone(UTC) - fetched_at).total_seconds()),
        )

        # Insertion order is intentional: schema is the first wire key.
        return {
            "schema": self.schema,
            "site": {
                "id": self.site.id,
                "name": self.site.name,
                "url": self.site.url,
            },
            "fetched_at": _format_datetime(self.site_fetched_at),
            "age_seconds": age_seconds,
            "date": self.date.isoformat(),
            "utc_offset": _format_utc_offset(self.utc_offset),
            "today": _totals_json(self.today),
            "yesterday": _totals_json(self.yesterday),
            "series": [
                {
                    "date": point.date.isoformat(),
                    "views": point.views,
                    "visitors": point.visitors,
                }
                for point in self.series
            ],
            "commerce": (
                {
                    "orders": self.commerce.orders,
                    "sales": self.commerce.sales,
                    "currency": self.commerce.currency,
                    "series": [
                        {
                            "date": row.date.isoformat(),
                            "orders": row.orders,
                            "sales": row.sales,
                        }
                        for row in self.commerce.series
                    ],
                }
                if self.commerce is not None
                else None
            ),
            "source": self.source,
        }


def snapshot_from_public_json(payload: object) -> StatsSnapshot:
    """Parse schema-2 public/cache JSON into a snapshot."""

    root = _mapping(payload, "snapshot")
    schema = _integer(root.get("schema"), "schema")
    if schema != SCHEMA:
        raise SnapshotFormatError(
            f"Unsupported snapshot schema {schema}; this version supports "
            f"schema {SCHEMA}."
        )

    site_data = _mapping(root.get("site"), "site")
    site_id_raw = site_data.get("id")
    site_id = None if site_id_raw is None else _integer(site_id_raw, "site.id")
    site = SiteRef(
        id=site_id,
        name=_string(site_data.get("name"), "site.name"),
        url=_string(site_data.get("url"), "site.url"),
    )

    fetched_at = _datetime(root.get("fetched_at"), "fetched_at")
    site_day = _date(root.get("date"), "date")
    try:
        utc_offset = parse_utc_offset(root.get("utc_offset"))
    except ValueError as error:
        raise SnapshotFormatError(f"utc_offset: {error}") from error
    today = _totals(root.get("today"), "today")
    yesterday = _totals(root.get("yesterday"), "yesterday")

    series_raw = root.get("series")
    if not isinstance(series_raw, list):
        raise SnapshotFormatError("series must be an array")
    series: list[DayPoint] = []
    for index, raw_point in enumerate(series_raw):
        point = _mapping(raw_point, f"series[{index}]")
        point_date = _date(point.get("date"), f"series[{index}].date")
        series.append(
            DayPoint(
                date=point_date,
                views=_count(point.get("views"), f"series[{index}].views"),
                visitors=_count(point.get("visitors"), f"series[{index}].visitors"),
            )
        )

    commerce_raw = root.get("commerce")
    commerce = None
    if commerce_raw is not None:
        commerce_data = _mapping(commerce_raw, "commerce")
        try:
            currency = parse_currency(commerce_data.get("currency"))
        except ValueError as error:
            raise SnapshotFormatError(f"commerce.currency: {error}") from error
        commerce = Commerce(
            orders=_count(commerce_data.get("orders"), "commerce.orders"),
            sales=_amount(commerce_data.get("sales"), "commerce.sales"),
            currency=currency,
            series=_order_series(commerce_data.get("series")),
        )
        for name in ("orders", "sales"):
            stated = getattr(commerce, name)
            if commerce.series and getattr(commerce.series[-1], name) != stated:
                # Today is stated twice on the wire; the view reads one and
                # the chart the other, so they may not disagree.
                raise SnapshotFormatError(
                    f"commerce.{name} must equal the last day of commerce.series "
                    f"({stated} != {getattr(commerce.series[-1], name)})"
                )

    _reject_repeated_days([point.date for point in series], "series")
    # The fetch keeps every day to the one it names: the footer dates the
    # figures by the fetch time on the site's clock, and the store screen reads
    # today's sales from the chart's last day.
    site_clock = fetched_at.astimezone(timezone(utc_offset)).date()
    if site_clock != site_day:
        raise SnapshotFormatError(
            f"fetched_at falls on {site_clock.isoformat()} on the site's clock, "
            f"not on date {site_day.isoformat()}"
        )
    if any(point.date > site_day for point in series):
        raise SnapshotFormatError(f"series runs past date {site_day.isoformat()}")
    if commerce is not None and commerce.series:
        last_day = max(row.date for row in commerce.series)
        if last_day != site_day:
            raise SnapshotFormatError(
                f"commerce.series must end on date {site_day.isoformat()}, "
                f"not {last_day.isoformat()}"
            )
    return StatsSnapshot(
        schema=schema,
        site=site,
        fetched_at=fetched_at,
        date=site_day,
        utc_offset=utc_offset,
        today=today,
        yesterday=yesterday,
        series=sorted(series, key=lambda point: point.date),
        commerce=commerce,
        source=_string(root.get("source"), "source"),
    )


_UTC_OFFSET = re.compile(r"([+-])(\d{2}):([0-5]\d)")


def parse_utc_offset(value: object) -> timedelta:
    """A UTC offset written as WordPress.com writes it, such as +02:00."""

    match = _UTC_OFFSET.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"{value!r} is not a UTC offset such as +02:00")
    sign, hours, minutes = match.groups()
    offset = timedelta(hours=int(hours), minutes=int(minutes))
    if offset > timedelta(hours=14):
        raise ValueError(f"{value} is further from UTC than any place on Earth")
    return -offset if sign == "-" else offset


_CURRENCY = re.compile(r"[A-Z]{3}")


def parse_currency(value: object) -> str:
    """A currency as WooCommerce names it: its three-letter code, such as USD."""

    if not isinstance(value, str) or _CURRENCY.fullmatch(value) is None:
        raise ValueError(f"{value!r} is not a currency code such as USD")
    return value


def zone_label(offset: timedelta) -> str:
    """A UTC offset as people write it: UTC, UTC+10, UTC+5:45, UTC-3."""

    if not offset:
        return "UTC"
    hours, minutes = divmod(abs(offset) // timedelta(minutes=1), 60)
    sign = "-" if offset < timedelta(0) else "+"
    return f"UTC{sign}{hours}" + (f":{minutes:02d}" if minutes else "")


def _format_utc_offset(offset: timedelta) -> str:
    minutes = round(offset.total_seconds() / 60)
    hours, minutes = divmod(abs(minutes), 60)
    return f"{'-' if offset < timedelta(0) else '+'}{hours:02d}:{minutes:02d}"


def _order_series(value: object) -> list[DayOrders]:
    if not isinstance(value, list):
        raise SnapshotFormatError("commerce.series must be an array")
    rows = [
        DayOrders(
            date=_date(
                _mapping(row, f"commerce.series[{index}]").get("date"),
                f"commerce.series[{index}].date",
            ),
            orders=_count(
                _mapping(row, f"commerce.series[{index}]").get("orders"),
                f"commerce.series[{index}].orders",
            ),
            sales=_amount(
                _mapping(row, f"commerce.series[{index}]").get("sales"),
                f"commerce.series[{index}].sales",
            ),
        )
        for index, row in enumerate(value)
    ]
    _reject_repeated_days([row.date for row in rows], "commerce.series")
    return sorted(rows, key=lambda row: row.date)


def _reject_repeated_days(dates: list[date], name: str) -> None:
    """One row per day: the renderer draws a bar per row and counts rows.

    A repeated date would be drawn twice and captioned as two days.
    """

    seen: set[date] = set()
    for day in dates:
        if day in seen:
            raise SnapshotFormatError(f"{name} has more than one {day.isoformat()}")
        seen.add(day)


def _date(value: object, name: str) -> date:
    try:
        return date.fromisoformat(_string(value, name))
    except ValueError as error:
        raise SnapshotFormatError(f"{name} must be YYYY-MM-DD") from error


def _totals_json(totals: Totals) -> dict[str, int]:
    return {
        "views": totals.views,
        "visitors": totals.visitors,
        "likes": totals.likes,
        "comments": totals.comments,
    }


def _totals(value: object, name: str) -> Totals:
    data = _mapping(value, name)
    return Totals(
        views=_count(data.get("views"), f"{name}.views"),
        visitors=_count(data.get("visitors"), f"{name}.visitors"),
        likes=_count(data.get("likes"), f"{name}.likes"),
        comments=_count(data.get("comments"), f"{name}.comments"),
    )


def _mapping(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise SnapshotFormatError(f"{name} must be an object")
    return value


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SnapshotFormatError(f"{name} must be an integer")
    return value


def _count(value: object, name: str) -> int:
    """An audience count is a magnitude; a negative one is corrupt input.

    Rejecting it here keeps the renderer from ever having to decide what a
    negative day looks like.
    """

    count = _integer(value, name)
    if count < 0:
        raise SnapshotFormatError(f"{name} must not be negative")
    return count


def is_finite_number(value: object) -> TypeGuard[int | float]:
    """Whether a JSON value is a number a float can hold: not a bool, NaN or
    infinity, nor a whole number too large to convert."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _amount(value: object, name: str) -> float:
    """A sales total: like a count, a magnitude, but in currency, with cents."""

    if not is_finite_number(value):
        raise SnapshotFormatError(f"{name} must be a number")
    if value < 0:
        raise SnapshotFormatError(f"{name} must not be negative")
    return float(value)


def _string(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise SnapshotFormatError(f"{name} must be a string")
    return value


def _datetime(value: object, name: str) -> datetime:
    raw = _string(value, name)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise SnapshotFormatError(f"{name} must be an ISO 8601 timestamp") from error
    if parsed.tzinfo is None:
        raise SnapshotFormatError(f"{name} must include a timezone")
    return parsed.astimezone(UTC)


def _format_datetime(value: datetime) -> str:
    """Written on the clock it carries, so a template can print it as it is."""

    return value.isoformat().replace("+00:00", "Z")
