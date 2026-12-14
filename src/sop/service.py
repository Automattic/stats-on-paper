"""Fetch a snapshot from WordPress.com or another `sop serve`, through the cache."""

from __future__ import annotations

import ipaddress
import logging
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from hashlib import sha256
from typing import Any
from urllib.parse import ParseResult, urlparse

import requests

from sop.auth import (
    AuthError,
    granted_blog,
    load_access_token,
    load_token_payload,
    token_matches_site,
)
from sop.cache import CacheError, SnapshotCache
from sop.client import (
    AuthenticationError,
    NoStoreData,
    ResponseError,
    StatsClient,
    TransientClientError,
    error_code,
)
from sop.config import Config, ConfigError, site_key
from sop.models import (
    SCHEMA,
    Commerce,
    DayOrders,
    DayPoint,
    SiteRef,
    SnapshotFormatError,
    StatsSnapshot,
    Totals,
    is_finite_number,
    parse_currency,
    parse_utc_offset,
    snapshot_from_public_json,
    zone_label,
)

LOGGER = logging.getLogger(__name__)

# What `sop serve` answers, with a 502, when its fetch stops on a dead login or
# on a setting, so a `sop` reading from it stops too rather than show its cache.
UPSTREAM_LOGIN_REJECTED = "wordpress_login_rejected"
UPSTREAM_SETUP_ERROR = "setup_error"


class SnapshotUnavailable(RuntimeError):
    """No fresh or cached snapshot can be returned."""


class ApiShapeError(RuntimeError):
    """A WordPress.com answer contradicted the recorded contract."""


@dataclass(frozen=True, kw_only=True)
class SnapshotService:
    """Cache policy around a callable that performs I/O."""

    cache: SnapshotCache
    fetch: Callable[[], StatsSnapshot]

    def get_snapshot(self, *, max_age: float = 0) -> StatsSnapshot:
        try:
            cached = self.cache.load()
        except CacheError as error:
            # The next successful fetch replaces it, so it must not stop every
            # command.
            LOGGER.warning("Ignoring unreadable snapshot cache: %s", error)
            cached = None
        if cached is not None and self.cache.is_fresh(cached, max_age=max_age):
            return cached

        # Not AuthenticationError or ConfigError: a dead login or a setting to
        # fix holds until someone acts, and an old frame would only hide it.
        try:
            fresh = self.fetch()
        except (
            ApiShapeError,
            ResponseError,
            SnapshotFormatError,
            TransientClientError,
            requests.RequestException,
        ) as error:
            if cached is None:
                raise SnapshotUnavailable(
                    f"Could not fetch stats and no cached snapshot exists: {error}"
                ) from error
            LOGGER.warning(
                "Could not fetch fresh stats, so using the snapshot fetched "
                "at %s %s: %s",
                f"{cached.site_fetched_at:%Y-%m-%d %H:%M}",
                zone_label(cached.utc_offset),
                error,
            )
            return cached

        self.cache.save(fresh)
        return fresh


def cache_key(config: Config) -> str:
    """Name the cache after where its numbers come from, so no site answers
    with another's. A store's ends in "+store", which `site_key` never writes,
    so the traffic and store screens never share a fallback."""

    if config.source == "url":
        source_url = config.source_url or ""
        return "url-" + sha256(source_url.encode("utf-8")).hexdigest()[:12]
    key = site_key(config.site or "")
    return f"{key}+store" if config.commerce else key


def build_service(config: Config) -> SnapshotService:
    cache = SnapshotCache(config.cache_dir, key=cache_key(config))
    if config.source == "url":
        refusal = source_url_refusal(config)
        if refusal is not None:
            raise ConfigError(refusal)
        return SnapshotService(cache=cache, fetch=lambda: _fetch_from_url(config))

    if not config.site:
        raise SnapshotUnavailable("Direct stats require WPCOM_SITE.")
    token = load_access_token(config.token_path)
    payload = load_token_payload(config.token_path)
    if not token_matches_site(payload, config.site):
        raise AuthError(
            f"The saved token grants {granted_blog(payload)}, but WPCOM_SITE "
            f"is {config.site}. Run `sop login` to authorize "
            f"{config.site}."
        )
    site = site_from_token(payload, configured_site=config.site)
    client = StatsClient(token=token, site=config.site)
    return SnapshotService(
        cache=cache,
        fetch=lambda: snapshot_from_client(client, config=config, site=site),
    )


def source_url_refusal(config: Config) -> str | None:
    """Why SOP_SOURCE_URL cannot be fetched as configured, or None if it can."""

    unusable = (
        "SOP_SOURCE_URL must be the other sop serve's whole address, starting "
        "with http:// or https://, such as http://192.168.1.20:5000, with no "
        "? or # part."
    )
    parsed = urlparse(config.source_url or "")
    try:
        # A port that is not a number only raises when read.
        _ = parsed.port
    except ValueError:
        return unusable
    # A query or fragment would swallow the path the fetch adds.
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.query
        or parsed.fragment
    ):
        return unusable
    if parsed.username is not None or parsed.password is not None:
        return (
            "SOP_SOURCE_URL must not hold a user name or password: `sop check` "
            "and its errors print the address. Use SOP_SERVE_TOKEN instead."
        )
    if config.serve_token and not _stays_private(parsed):
        return (
            "SOP_SOURCE_URL must start with https://, or name an address on "
            "this network such as http://192.168.1.20:5000: SOP_SERVE_TOKEN "
            "would otherwise cross the internet in plain text."
        )
    return None


def _stays_private(parsed: ParseResult) -> bool:
    """Whether a header sent there is encrypted or stays on this network.

    Only localhost and .local names are sure to be looked up here; any other
    name may resolve anywhere, one with no dot too, since the system may add
    its search domain to it.
    """

    if parsed.scheme == "https":
        return True
    host = parsed.hostname or ""
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        # The system also reads a bare or hex number, such as 134744072, as an
        # IPv4 address.
        packed = socket.inet_aton(host)
    except OSError:
        return host == "localhost" or host.endswith(".local")
    return not ipaddress.ip_address(packed).is_global


def site_from_token(payload: Mapping[str, Any], *, configured_site: str) -> SiteRef:
    """The site as configured, with its ID from the token; a site configured
    by its ID takes the token's address.

    `GET /sites/{site}` needs the `sites` scope, which a stats login lacks.
    """

    blog_id = str(payload.get("blog_id"))
    url = payload.get("blog_url")
    expected = configured_site.strip().lower()
    # A mapped domain's blog_url is its internal *.wordpress.com address, so
    # the configured site names it unless the two agree. A site configured by
    # its ID has no other address than blog_url.
    if not (
        isinstance(url, str)
        and url
        and (
            (urlparse(url).hostname or "").lower() == expected
            or (expected.isdigit() and token_matches_site(payload, configured_site))
        )
    ):
        url = f"https://{expected}"
    return SiteRef(
        id=int(blog_id) if blog_id.isdigit() else None,
        name=configured_site,
        url=url,
    )


def snapshot_from_client(
    client: StatsClient,
    *,
    config: Config,
    site: SiteRef,
    now: datetime | None = None,
) -> StatsSnapshot:
    # Asked for no day, WordPress.com answers for the site's own today, names
    # it, and gives the UTC offset it counts the site's days in.
    today_payload = client.summary()
    site_today = _summary_day(today_payload)
    try:
        utc_offset = parse_utc_offset(today_payload.get("utc_offset"))
    except ValueError as error:
        raise ApiShapeError(f"stats/summary utc_offset: {error}.") from error
    today = parse_summary(today_payload)
    # The footer dates the numbers by the fetch time on the site's clock, so
    # that time is kept within the named day: a fetch that straddles the
    # site's midnight, or a clock a few seconds off, would print the other day.
    day_starts = datetime.combine(site_today, time(), tzinfo=timezone(utc_offset))
    fetched_at = min(
        max(now or datetime.now(UTC), day_starts),
        day_starts + timedelta(days=1, seconds=-1),
    )

    # Every later answer names its days; one for another day would put its
    # numbers under this day's.
    site_yesterday = site_today - timedelta(days=1)
    yesterday_payload = client.summary(date=site_yesterday.isoformat())
    answered = _summary_day(yesterday_payload)
    if answered != site_yesterday:
        raise ApiShapeError(
            f"stats/summary answered {answered.isoformat()} when asked for "
            f"{site_yesterday.isoformat()}."
        )
    yesterday = parse_summary(yesterday_payload)
    series = parse_visits(
        client.visits(date=site_today.isoformat(), quantity=config.series_days)
    )
    if series and series[-1].date > site_today:
        raise ApiShapeError(
            f"stats/visits answered {series[-1].date.isoformat()}, after "
            f"{site_today.isoformat()}, the day it was asked to end on."
        )

    return StatsSnapshot(
        schema=SCHEMA,
        site=site,
        fetched_at=fetched_at.astimezone(UTC),
        date=site_today,
        utc_offset=utc_offset,
        today=today,
        yesterday=yesterday,
        series=series,
        commerce=(
            _orders(client, site_today, config.series_days) if config.commerce else None
        ),
        source="wpcom",
    )


def _orders(client: StatsClient, day: date, quantity: int) -> Commerce:
    """The store's orders. A refusal holds until a setting or the login
    changes, so it is a ConfigError, which the cache never hides."""

    try:
        payload = client.commerce_orders(date=day.isoformat(), quantity=quantity)
    except AuthenticationError as error:
        # The stats calls just worked with this login; the orders endpoint
        # refuses one that may read only stats.
        raise ConfigError(
            "WordPress.com accepted this login for stats but refused it for "
            "orders. With SOP_VIEW=commerce in .env, run `sop login` again as "
            "an administrator or shop manager of the store. If the site has no "
            "WooCommerce store, set SOP_VIEW=stats instead."
        ) from error
    except NoStoreData as error:
        if error.code == "woocommerce_stats_error":
            # WooCommerce's permission check passed before this answer, so
            # logging in again would not help.
            advice = (
                "WordPress.com has no WooCommerce data for this site, which "
                "reaches it through Jetpack. If the site has no store, set "
                "SOP_VIEW=stats."
            )
        else:
            advice = (
                "This login may not read the store's data. If the site has "
                "no WooCommerce store, set SOP_VIEW=stats. If it has one, "
                "run `sop login` again as an "
                "administrator or shop manager whose WordPress.com account "
                "is connected to the site through Jetpack."
            )
        raise ConfigError(f"{error} {advice}") from error
    return parse_commerce(payload, expected_date=day)


def _summary_day(payload: dict[str, Any]) -> date:
    value: Any = payload.get("date")
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ApiShapeError(
            f"stats/summary date {value!r} is not a YYYY-MM-DD day."
        ) from error


def parse_summary(payload: dict[str, Any]) -> Totals:
    return Totals(
        views=_count(payload.get("views"), "stats/summary views"),
        visitors=_count(payload.get("visitors"), "stats/summary visitors"),
        likes=_count(payload.get("likes"), "stats/summary likes"),
        comments=_count(payload.get("comments"), "stats/summary comments"),
    )


def parse_visits(payload: dict[str, Any]) -> list[DayPoint]:
    return [
        DayPoint(
            date=day,
            views=_count(views, f"stats/visits {day} views"),
            visitors=_count(visitors, f"stats/visits {day} visitors"),
        )
        for day, (views, visitors) in _daily_rows(
            payload, "stats/visits", ("views", "visitors")
        )
    ]


def parse_commerce(payload: dict[str, Any], *, expected_date: date) -> Commerce:
    """The daily orders and sales; today's is the row for `expected_date`.

    That row must be there: the endpoint has never been captured live, and the
    last row could be yesterday's.
    """

    rows = _daily_rows(payload, "stats/orders", ("orders", "total_sales", "currency"))
    if not rows or rows[-1][0] != expected_date:
        raise ApiShapeError(f"stats/orders does not cover {expected_date.isoformat()}.")
    series: list[DayOrders] = []
    currencies: set[str] = set()
    for day, (orders, sales, currency) in rows:
        try:
            currencies.add(parse_currency(currency))
        except ValueError as error:
            raise ApiShapeError(f"stats/orders currency {error}.") from error
        series.append(
            DayOrders(
                date=day,
                orders=_count(orders, f"stats/orders {day} orders"),
                sales=_amount(sales, f"stats/orders {day} total_sales"),
            )
        )
    # WordPress.com stamps every row with the store's one currency; two could
    # not share the chart's axis.
    if len(currencies) > 1:
        raise ApiShapeError(
            f"stats/orders names more than one currency: "
            f"{', '.join(sorted(currencies))}."
        )
    return Commerce(
        orders=series[-1].orders,
        sales=series[-1].sales,
        currency=currencies.pop(),
        series=series,
    )


def _daily_rows(
    payload: dict[str, Any], endpoint: str, columns: tuple[str, ...]
) -> list[tuple[date, list[Any]]]:
    """A fields-and-data answer as each day's values of `columns`, oldest
    first. A day reported twice is refused: the chart would draw it twice."""

    fields = payload.get("fields")
    data = payload.get("data")
    wanted = ("period", *columns)
    if (
        not isinstance(fields, list)
        or not all(isinstance(field, str) for field in fields)
        or not set(wanted).issubset(fields)
    ):
        raise ApiShapeError(f"{endpoint} fields must include {', '.join(wanted)}.")
    if not isinstance(data, list):
        raise ApiShapeError(f"{endpoint} response is missing data.")
    indexes = [fields.index(field) for field in wanted]

    rows: dict[date, list[Any]] = {}
    for number, row in enumerate(data):
        if not isinstance(row, list) or len(row) <= max(indexes):
            raise ApiShapeError(f"{endpoint} row {number} does not match fields.")
        period, *values = (row[index] for index in indexes)
        try:
            day = date.fromisoformat(period)
        except (TypeError, ValueError) as error:
            raise ApiShapeError(
                f"{endpoint} row {number} has unknown day {period!r}."
            ) from error
        if day in rows:
            raise ApiShapeError(f"{endpoint} returned more than one {day}.")
        rows[day] = values
    return sorted(rows.items())


def _fetch_from_url(config: Config) -> StatsSnapshot:
    url = config.source_url or ""
    token = config.serve_token
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = requests.get(
        f"{url.rstrip('/')}/v1/stats.json", headers=headers, timeout=20
    )
    if response.status_code in {401, 403}:
        # A setting here, not a WordPress.com login, so a `sop serve` reading
        # from this one passes it on as a setting.
        raise ConfigError(
            f"The snapshot server at {url} refused SOP_SERVE_TOKEN "
            f"({response.status_code}). Set it in .env to the token that "
            "server's sop serve uses."
        )
    upstream = error_code(response) if response.status_code == 502 else None
    if upstream == UPSTREAM_SETUP_ERROR:
        raise ConfigError(
            f"The snapshot server at {url} stopped on a setting that needs "
            "changing there; its log says which. Run `sop check` on that machine."
        )
    if upstream == UPSTREAM_LOGIN_REJECTED:
        raise AuthenticationError(
            f"The snapshot server at {url} can no longer read stats: WordPress.com "
            "rejected its login. Run `sop login` on that machine, then restart "
            "its `sop serve`, which reads the login only when it starts."
        )
    response.raise_for_status()
    return snapshot_from_public_json(response.json())


def _count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiShapeError(f"{name} is not a whole number.")
    if value < 0:
        raise ApiShapeError(f"{name} must not be negative.")
    return value


def _amount(value: object, name: str) -> float:
    if not is_finite_number(value):
        raise ApiShapeError(f"{name} is not a number.")
    if value < 0:
        raise ApiShapeError(f"{name} must not be negative.")
    return float(value)
