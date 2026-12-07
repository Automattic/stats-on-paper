"""Build and refresh ``StatsSnapshot`` objects."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from hashlib import sha256
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

from sop.auth import (
    AuthError,
    granted_blog,
    load_access_token,
    load_token_payload,
    saved_token_path,
    token_matches_site,
)
from sop.cache import CacheError, SnapshotCache
from sop.client import (
    AuthenticationError,
    ResponseError,
    StatsClient,
    TransientClientError,
    error_code,
)
from sop.config import Config, site_key
from sop.models import (
    Commerce,
    DayOrders,
    DayPoint,
    SiteRef,
    SnapshotFormatError,
    StatsSnapshot,
    Totals,
    snapshot_from_public_json,
)

LOGGER = logging.getLogger(__name__)


# What `sop serve` answers, with status 502, when WordPress.com rejects its own
# token, so a `sop` reading from it can raise an authentication error too.
UPSTREAM_LOGIN_REJECTED = "wordpress_login_rejected"


class SnapshotUnavailable(RuntimeError):
    """No fresh or cached snapshot can be returned."""


class ApiShapeError(RuntimeError):
    """A live API response contradicted the recorded contract."""


class SnapshotService:
    """Cache policy around a callable that performs I/O."""

    def __init__(
        self,
        *,
        cache: SnapshotCache,
        fetch: Callable[[], StatsSnapshot],
        timezone: tzinfo = UTC,
    ) -> None:
        self.cache = cache
        self.fetch = fetch
        # Where the site's day starts and ends, so a cached snapshot is never
        # reused across the site's midnight.
        self.timezone = timezone

    def seconds_fresh(self, snapshot: StatsSnapshot, *, max_age: float) -> float:
        """How much longer `get_snapshot(max_age=...)` would reuse a snapshot."""

        return self.cache.seconds_fresh(
            snapshot, max_age=max_age, timezone=self.timezone
        )

    def get_snapshot(self, *, max_age: float = 0) -> StatsSnapshot:
        try:
            cached = self.cache.load()
        except CacheError as error:
            # A file an older build wrote, or a half-written one, must not stop
            # every command; the next successful fetch replaces it.
            LOGGER.warning("Ignoring unreadable snapshot cache: %s", error)
            cached = None
        if cached is not None and self.cache.is_fresh(
            cached, max_age=max_age, timezone=self.timezone
        ):
            return cached

        try:
            fresh = self.fetch()
        except AuthenticationError:
            raise
        except (
            ApiShapeError,
            ResponseError,
            SnapshotFormatError,
            TransientClientError,
            requests.RequestException,
        ) as error:
            if cached is not None:
                # Say why the numbers are old: a scheduled job's log is often
                # the only place anyone will look.
                LOGGER.warning(
                    "Could not fetch fresh stats, so using the snapshot fetched "
                    "at %s: %s",
                    cached.fetched_at.isoformat(timespec="minutes"),
                    error,
                )
                return cached
            raise SnapshotUnavailable(
                f"Could not fetch stats and no cached snapshot exists: {error}"
            ) from error

        try:
            self.cache.save(fresh)
        except CacheError as error:
            # A full SD card or a read-only folder must not cost the panel the
            # numbers it has just fetched.
            LOGGER.warning("Showing fresh stats without caching them: %s", error)
        return fresh


def cache_key(config: Config) -> str:
    """Name the cache after where its numbers come from.

    Changing WPCOM_SITE or SOP_SOURCE_URL then starts a new file, so a failed
    first fetch can never answer, or push to a TRMNL, with another site's
    numbers. A site name stays readable; a URL is hashed.
    """

    if config.source == "url":
        source_url = config.source_url or ""
        return "url-" + sha256(source_url.encode("utf-8")).hexdigest()[:12]
    return site_key(config.site or "")


def build_service(config: Config) -> SnapshotService:
    cache = SnapshotCache(config.cache_dir, key=cache_key(config))
    if config.source == "url":
        if not config.source_url:
            raise SnapshotUnavailable("SOP_SOURCE=url requires SOP_SOURCE_URL.")
        source_url = config.source_url
        return SnapshotService(
            cache=cache,
            fetch=lambda: _fetch_from_url(source_url, token=config.serve_token),
            timezone=ZoneInfo(config.timezone),
        )

    if not config.site:
        raise SnapshotUnavailable("Direct stats require WPCOM_SITE.")
    token_path = saved_token_path(config)
    token = load_access_token(token_path)
    payload = load_token_payload(token_path)
    if payload.get("scope") == "global":
        site = SiteRef(id=None, name=config.site, url=f"https://{config.site}")
    elif payload.get("verified_site") == config.site or token_matches_site(
        payload, config.site
    ):
        site = site_from_token(payload, configured_site=config.site)
    else:
        raise AuthError(
            f"The saved token grants {granted_blog(payload)}, but WPCOM_SITE "
            f"is {config.site}. Run `sop login` to authorize "
            f"{config.site}."
        )
    client = StatsClient(token=token, site=config.site)
    return SnapshotService(
        cache=cache,
        fetch=lambda: snapshot_from_client(client, config=config, site=site),
        timezone=ZoneInfo(config.timezone),
    )


def site_from_token(payload: Mapping[str, Any], *, configured_site: str) -> SiteRef:
    """Build the site reference from the login payload.

    Reading `GET /sites/{site}` requires the broader `sites` API scope, which
    the least-privilege `stats` token deliberately does not carry. The token
    response already identifies the authorized blog.
    """

    raw_id = payload.get("blog_id")
    site_id: int | None = None
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        site_id = raw_id
    elif isinstance(raw_id, str) and raw_id.isdigit():
        site_id = int(raw_id)

    expected = configured_site.strip().lower()
    url = payload.get("blog_url")
    keep_url = False
    if isinstance(url, str) and url:
        host = urlparse(url).hostname or ""
        # A mapped custom domain makes blog_url report the internal
        # *.wordpress.com address; display identity follows the configured
        # site unless the two agree.
        keep_url = host.lower() == expected or (
            expected.isdigit() and str(raw_id) == expected
        )
    if not keep_url or not isinstance(url, str):
        url = f"https://{expected}"
    return SiteRef(id=site_id, name=configured_site, url=url)


def snapshot_from_client(
    client: StatsClient,
    *,
    config: Config,
    site: SiteRef,
    now: datetime | None = None,
) -> StatsSnapshot:
    """Turn thin endpoint responses into the stable model."""

    current = now or datetime.now(UTC)
    local = current.astimezone(ZoneInfo(config.timezone))
    site_today = local.date()
    today_payload = client.summary(date=site_today.isoformat())

    # WordPress.com counts the site's stats in days at the site's own UTC
    # offset and says which with every summary. Where SOP_TZ disagrees, the
    # site's offset decides which day is today, so a wrong or unset SOP_TZ
    # cannot put yesterday's totals, or an empty tomorrow, under TODAY.
    offset = _utc_offset(today_payload)
    local_offset = local.utcoffset()
    assert local_offset is not None
    if offset is not None and offset != local_offset.total_seconds() / 3600:
        actual = (current.astimezone(UTC) + timedelta(hours=offset)).date()
        LOGGER.warning(
            "SOP_TZ is %s, but WordPress.com counts this site's stats at "
            "UTC%+g, where it is %s. Using the site's day; set SOP_TZ to the "
            "site's timezone.",
            config.timezone,
            offset,
            actual.isoformat(),
        )
        if actual != site_today:
            site_today = actual
            today_payload = client.summary(date=site_today.isoformat())
    site_yesterday = site_today - timedelta(days=1)

    today = parse_summary(today_payload)
    yesterday = parse_summary(client.summary(date=site_yesterday.isoformat()))
    series = parse_visits(client.visits(quantity=config.series_days))

    commerce: Commerce | None = None
    if config.commerce:
        try:
            commerce = parse_commerce(
                client.commerce_orders(
                    date=site_today.isoformat(), quantity=config.series_days
                ),
                expected_date=site_today,
            )
        except (ResponseError, ApiShapeError) as error:
            # A site without a store answers with an error status, and this
            # endpoint has never been captured live, so its shape may differ.
            # Neither will change by trying again, and the daily stats are
            # still good, so they are kept without orders. A timeout or server
            # error propagates instead: the last snapshot, orders included, is
            # better than a fresh one that silently lacks them.
            LOGGER.warning("Fetched the stats without orders: %s", error)
            commerce = None
        except AuthenticationError:
            # The stats calls just worked with this login, so it is not dead;
            # it may only read stats. Asking for `sop login` would not help.
            LOGGER.warning(
                "Fetched the stats without orders: WordPress.com accepted this "
                "login for stats but refused it for orders. If the site has no "
                "store, set SOP_COMMERCE=false."
            )
            commerce = None

    return StatsSnapshot(
        schema=1,
        site=site,
        fetched_at=current.astimezone(UTC),
        today=today,
        yesterday=yesterday,
        series=sorted(series, key=lambda point: point.date),
        commerce=commerce,
        source="wpcom",
    )


def _utc_offset(payload: dict[str, Any]) -> float | None:
    """The site's UTC offset in hours, as a summary states it, if it does.

    A value that is not a plausible offset is ignored rather than trusted.
    """

    value = payload.get("utc_offset")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if -12 <= value <= 14 else None


def parse_summary(payload: dict[str, Any]) -> Totals:
    return Totals(
        views=_integer(payload, "views", endpoint="stats/summary"),
        visitors=_integer(payload, "visitors", endpoint="stats/summary"),
        likes=_integer(payload, "likes", endpoint="stats/summary"),
        comments=_integer(payload, "comments", endpoint="stats/summary"),
    )


def parse_visits(payload: dict[str, Any]) -> list[DayPoint]:
    fields = payload.get("fields")
    data = payload.get("data")
    if not isinstance(fields, list) or not all(
        isinstance(field, str) for field in fields
    ):
        raise ApiShapeError("stats/visits response is missing string fields.")
    if not isinstance(data, list):
        raise ApiShapeError("stats/visits response is missing data.")
    required = {"period", "views", "visitors"}
    if not required.issubset(fields):
        raise ApiShapeError(
            "stats/visits fields must include period, views, and visitors."
        )
    indexes = {field: fields.index(field) for field in required}

    points: list[DayPoint] = []
    for row_index, row in enumerate(data):
        if not isinstance(row, list):
            raise ApiShapeError(f"stats/visits data row {row_index} is not an array.")
        try:
            raw_period = row[indexes["period"]]
            raw_views = row[indexes["views"]]
            raw_visitors = row[indexes["visitors"]]
        except IndexError as error:
            raise ApiShapeError(
                f"stats/visits data row {row_index} is shorter than fields."
            ) from error
        if not isinstance(raw_period, str):
            raise ApiShapeError(f"stats/visits row {row_index} period is not a string.")
        try:
            period = date.fromisoformat(raw_period)
        except ValueError as error:
            raise ApiShapeError(
                f"stats/visits row {row_index} has unknown day {raw_period!r}."
            ) from error
        points.append(
            DayPoint(
                date=period,
                views=_row_integer(raw_views, "views", row_index),
                visitors=_row_integer(raw_visitors, "visitors", row_index),
            )
        )
    _one_row_per_day([point.date for point in points], endpoint="stats/visits")
    return points


def parse_commerce(payload: dict[str, Any], *, expected_date: date) -> Commerce:
    """Parse the daily orders series; today is the row for `expected_date`.

    Rows are sorted by date before that row is taken, mirroring what
    `snapshot_from_client` does for the visits series, so the parser and the
    wire reader agree on ordering. The requested day must be present: this
    endpoint has never been captured live, and taking whatever row came last
    would silently label yesterday's orders as today's.
    """

    fields = payload.get("fields")
    data = payload.get("data")
    if not isinstance(fields, list) or not {"period", "orders"}.issubset(fields):
        raise ApiShapeError("stats/orders fields must include period and orders.")
    if not isinstance(data, list) or not data:
        raise ApiShapeError("stats/orders response is missing data.")
    period_index = fields.index("period")
    orders_index = fields.index("orders")

    rows: list[DayOrders] = []
    for row_index, row in enumerate(data):
        if not isinstance(row, list) or len(row) <= max(period_index, orders_index):
            raise ApiShapeError(
                f"stats/orders data row {row_index} does not match fields."
            )
        raw_period = row[period_index]
        if not isinstance(raw_period, str):
            raise ApiShapeError(f"stats/orders row {row_index} period is not a string.")
        try:
            period = date.fromisoformat(raw_period)
        except ValueError as error:
            raise ApiShapeError(
                f"stats/orders row {row_index} has unknown day {raw_period!r}."
            ) from error
        rows.append(
            DayOrders(
                date=period,
                orders=_row_integer(row[orders_index], "orders", row_index),
            )
        )
    _one_row_per_day([row.date for row in rows], endpoint="stats/orders")
    rows.sort(key=lambda row: row.date)
    if rows[-1].date != expected_date:
        raise ApiShapeError(
            f"stats/orders does not cover {expected_date.isoformat()}; "
            f"its latest day is {rows[-1].date.isoformat()}."
        )
    return Commerce(orders=rows[-1].orders, series=rows)


def _one_row_per_day(days: list[date], *, endpoint: str) -> None:
    """Reject a day reported twice.

    The chart would draw it twice, and the snapshot reader refuses it, so a
    cached copy could never be read back.
    """

    seen: set[date] = set()
    for day in days:
        if day in seen:
            raise ApiShapeError(f"{endpoint} returned more than one {day.isoformat()}.")
        seen.add(day)


def _fetch_from_url(url: str, *, token: str | None) -> StatsSnapshot:
    endpoint = f"{url.rstrip('/')}/v1/stats.json"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = requests.get(endpoint, headers=headers, timeout=20)
    if response.status_code in {401, 403}:
        raise AuthenticationError(
            f"The snapshot server rejected SOP_SERVE_TOKEN ({response.status_code})."
        )
    if response.status_code == 502 and error_code(response) == UPSTREAM_LOGIN_REJECTED:
        raise AuthenticationError(
            f"The snapshot server at {url} can no longer read stats: WordPress.com "
            "rejected its login. Run `sop login` on that machine."
        )
    response.raise_for_status()
    return snapshot_from_public_json(response.json())


def _integer(payload: dict[str, Any], key: str, *, endpoint: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiShapeError(f"{endpoint} response is missing integer {key}.")
    if value < 0:
        raise ApiShapeError(f"{endpoint} {key} must not be negative.")
    return value


def _row_integer(value: object, field: str, row_index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiShapeError(
            f"API data row {row_index} field {field} is not an integer."
        )
    if value < 0:
        raise ApiShapeError(
            f"API data row {row_index} field {field} must not be negative."
        )
    return value
