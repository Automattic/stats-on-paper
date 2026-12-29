"""The snapshot every source produces and every screen draws, and its JSON."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from itertools import pairwise
from typing import Any, TypeGuard, TypeVar

SCHEMA = 2


class SnapshotFormatError(ValueError):
    """A snapshot JSON object does not match schema 2."""


# The days a screen's figures can cover, all of them up to and with today.
PERIODS = {"today": 1, "7-days": 7, "30-days": 30}


@dataclass(frozen=True)
class Totals:
    """A day's counts. A source leaves what it does not count as None: Parse.ly
    has no visitors to a whole site, likes, or comments, and WordPress.com no
    engaged time."""

    views: int
    visitors: int | None
    likes: int | None
    comments: int | None
    engaged_minutes: float | None = None


@dataclass(frozen=True)
class DayPoint:
    date: date
    views: int
    visitors: int | None
    engaged_minutes: float | None = None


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
    """Today's orders and sales, which equal the last day of `series`, and the
    currency the sales are counted in."""

    orders: int
    sales: float
    currency: str
    series: list[DayOrders]


@dataclass(frozen=True)
class TopPost:
    title: str
    views: int


@dataclass(frozen=True)
class StatsSnapshot:
    schema: int
    site: SiteRef
    fetched_at: datetime
    # The site's day that `today` covers, as WordPress.com named it or as
    # PARSELY_TIME_ZONE has it, and the UTC offset the site's days are counted in.
    date: date
    utc_offset: timedelta
    today: Totals
    yesterday: Totals
    series: list[DayPoint]
    commerce: Commerce | None
    source: str
    # Each period's most viewed posts, the most viewed first; only Parse.ly has
    # them.
    posts: dict[str, list[TopPost]] | None = None

    @property
    def day_ends_at(self) -> datetime:
        """The site's midnight after `date`, when `today` stops being today."""

        return datetime.combine(
            self.date + timedelta(days=1), time(), tzinfo=timezone(self.utc_offset)
        )

    @property
    def site_fetched_at(self) -> datetime:
        return self.fetched_at.astimezone(timezone(self.utc_offset))

    def to_public_json(self, *, now: datetime | None = None) -> dict[str, Any]:
        age = (now or datetime.now(UTC)) - self.fetched_at
        # `schema` stays the first key, and everything sits at the root.
        return {
            "schema": self.schema,
            "site": asdict(self.site),
            # On the site's clock, so a reader can print it as it is.
            "fetched_at": self.site_fetched_at.isoformat().replace("+00:00", "Z"),
            "age_seconds": max(0, int(age.total_seconds())),
            "date": self.date.isoformat(),
            "utc_offset": _format_utc_offset(self.utc_offset),
            "today": asdict(self.today),
            "yesterday": asdict(self.yesterday),
            "series": [
                {
                    "date": point.date.isoformat(),
                    "views": point.views,
                    "visitors": point.visitors,
                    "engaged_minutes": point.engaged_minutes,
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
            "posts": (
                {
                    period: [asdict(post) for post in posts]
                    for period, posts in self.posts.items()
                }
                if self.posts is not None
                else None
            ),
            "source": self.source,
        }


def snapshot_from_public_json(payload: object) -> StatsSnapshot:
    """Read the JSON back, held to the rules the fetch keeps."""

    root = _mapping(payload, "snapshot")
    schema = _integer(root.get("schema"), "schema")
    if schema != SCHEMA:
        raise SnapshotFormatError(
            f"Unsupported snapshot schema {schema}; this version supports "
            f"schema {SCHEMA}."
        )

    site_data = _mapping(root.get("site"), "site")
    site_id = site_data.get("id")
    site = SiteRef(
        id=None if site_id is None else _integer(site_id, "site.id"),
        name=_string(site_data.get("name"), "site.name"),
        url=_string(site_data.get("url"), "site.url"),
    )
    fetched_at = _datetime(root.get("fetched_at"), "fetched_at")
    site_day = _date(root.get("date"), "date")
    try:
        utc_offset = parse_utc_offset(root.get("utc_offset"))
    except ValueError as error:
        raise SnapshotFormatError(f"utc_offset: {error}") from error

    series = _by_day(
        [
            DayPoint(
                date=_date(row.get("date"), f"{where}.date"),
                views=_count(row.get("views"), f"{where}.views"),
                visitors=_optional(_count, row.get("visitors"), f"{where}.visitors"),
                engaged_minutes=_optional(
                    _amount, row.get("engaged_minutes"), f"{where}.engaged_minutes"
                ),
            )
            for where, row in _objects(root.get("series"), "series")
        ],
        "series",
    )

    commerce = None
    if root.get("commerce") is not None:
        commerce_data = _mapping(root["commerce"], "commerce")
        try:
            currency = parse_currency(commerce_data.get("currency"))
        except ValueError as error:
            raise SnapshotFormatError(f"commerce.currency: {error}") from error
        commerce = Commerce(
            orders=_count(commerce_data.get("orders"), "commerce.orders"),
            sales=_amount(commerce_data.get("sales"), "commerce.sales"),
            currency=currency,
            series=_by_day(
                [
                    DayOrders(
                        date=_date(row.get("date"), f"{where}.date"),
                        orders=_count(row.get("orders"), f"{where}.orders"),
                        sales=_amount(row.get("sales"), f"{where}.sales"),
                    )
                    for where, row in _objects(
                        commerce_data.get("series"), "commerce.series"
                    )
                ],
                "commerce.series",
            ),
        )

    posts = None
    if root.get("posts") is not None:
        lists = _mapping(root["posts"], "posts")
        posts = {
            period: [
                TopPost(
                    title=_string(row.get("title"), f"{where}.title"),
                    views=_count(row.get("views"), f"{where}.views"),
                )
                for where, row in _objects(lists.get(period), f"posts.{period}")
            ]
            for period in PERIODS
        }

    today = _totals(root.get("today"), "today")
    yesterday = _totals(root.get("yesterday"), "yesterday")
    # A period adds up its days, so a gap would read as a day without any.
    for name in ("visitors", "engaged_minutes"):
        counts = [getattr(day, name) for day in (today, yesterday, *series)]
        if len({count is None for count in counts}) > 1:
            raise SnapshotFormatError(f"{name} on some days and not on others")

    # The footer dates the figures by the fetch time on the site's clock, and
    # the store screen reads today's sales from the chart's last day, so a
    # snapshot whose days disagree would print one day's numbers as another's.
    site_clock = fetched_at.astimezone(timezone(utc_offset)).date()
    if site_clock != site_day:
        raise SnapshotFormatError(
            f"fetched_at falls on {site_clock.isoformat()} on the site's clock, "
            f"not on date {site_day.isoformat()}"
        )
    if series and series[-1].date > site_day:
        raise SnapshotFormatError(f"series runs past date {site_day.isoformat()}")
    if commerce is not None and commerce.series:
        last = commerce.series[-1]
        if last.date != site_day:
            raise SnapshotFormatError(
                f"commerce.series must end on date {site_day.isoformat()}, "
                f"not {last.date.isoformat()}"
            )
        if (last.orders, last.sales) != (commerce.orders, commerce.sales):
            raise SnapshotFormatError(
                "commerce.orders and commerce.sales must equal the last day of "
                "commerce.series"
            )

    return StatsSnapshot(
        schema=schema,
        site=site,
        fetched_at=fetched_at,
        date=site_day,
        utc_offset=utc_offset,
        today=today,
        yesterday=yesterday,
        series=series,
        commerce=commerce,
        source=_string(root.get("source"), "source"),
        posts=posts,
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
    hours, minutes = divmod(abs(offset) // timedelta(minutes=1), 60)
    return f"{'-' if offset < timedelta(0) else '+'}{hours:02d}:{minutes:02d}"


def is_finite_number(value: object) -> TypeGuard[int | float]:
    """Whether a JSON value is a number a float can hold: not a bool, NaN or
    infinity, nor a whole number too large to convert."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


_Day = TypeVar("_Day", DayPoint, DayOrders)
_Number = TypeVar("_Number", int, float)


def _by_day(rows: list[_Day], name: str) -> list[_Day]:
    """Oldest first, each day once: the renderer draws a bar per row."""

    rows = sorted(rows, key=lambda row: row.date)
    for earlier, later in pairwise(rows):
        if earlier.date == later.date:
            raise SnapshotFormatError(f"{name} has more than one {later.date}")
    return rows


def _objects(value: object, name: str) -> list[tuple[str, dict[str, Any]]]:
    """Each object of the array `name`, with where it is, such as series[2]."""

    if not isinstance(value, list):
        raise SnapshotFormatError(f"{name} must be an array")
    return [
        (f"{name}[{index}]", _mapping(item, f"{name}[{index}]"))
        for index, item in enumerate(value)
    ]


def _totals(value: object, name: str) -> Totals:
    data = _mapping(value, name)
    return Totals(
        views=_count(data.get("views"), f"{name}.views"),
        visitors=_optional(_count, data.get("visitors"), f"{name}.visitors"),
        likes=_optional(_count, data.get("likes"), f"{name}.likes"),
        comments=_optional(_count, data.get("comments"), f"{name}.comments"),
        engaged_minutes=_optional(
            _amount, data.get("engaged_minutes"), f"{name}.engaged_minutes"
        ),
    )


def _optional(
    parse: Callable[[object, str], _Number], value: object, name: str
) -> _Number | None:
    """A figure its source may not count, which is written as null."""

    return None if value is None else parse(value, name)


def _mapping(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SnapshotFormatError(f"{name} must be an object")
    return value


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SnapshotFormatError(f"{name} must be an integer")
    return value


def _count(value: object, name: str) -> int:
    """A count; a negative one is corrupt input, not a quiet day."""

    count = _integer(value, name)
    if count < 0:
        raise SnapshotFormatError(f"{name} must not be negative")
    return count


def _amount(value: object, name: str) -> float:
    if not is_finite_number(value):
        raise SnapshotFormatError(f"{name} must be a number")
    if value < 0:
        raise SnapshotFormatError(f"{name} must not be negative")
    return float(value)


def _string(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise SnapshotFormatError(f"{name} must be a string")
    return value


def _date(value: object, name: str) -> date:
    try:
        return date.fromisoformat(_string(value, name))
    except ValueError as error:
        raise SnapshotFormatError(f"{name} must be YYYY-MM-DD") from error


def _datetime(value: object, name: str) -> datetime:
    raw = _string(value, name)
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as error:
        raise SnapshotFormatError(f"{name} must be an ISO 8601 timestamp") from error
    if parsed.tzinfo is None:
        raise SnapshotFormatError(f"{name} must include a timezone")
    return parsed.astimezone(UTC)
