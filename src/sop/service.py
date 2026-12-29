"""Fetch a snapshot from WordPress.com, Parse.ly, or another `sop serve`, through
the cache."""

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
from zoneinfo import ZoneInfo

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
from sop.config import Config, ConfigError, require, site_key
from sop.models import (
    PERIODS,
    SCHEMA,
    Commerce,
    DayOrders,
    DayPoint,
    SiteRef,
    SnapshotFormatError,
    StatsSnapshot,
    TopPost,
    Totals,
    is_finite_number,
    parse_currency,
    parse_utc_offset,
    snapshot_from_public_json,
    zone_label,
)
from sop.parsely import ParselyClient

LOGGER = logging.getLogger(__name__)

# What `sop serve` answers, with a 502, when its fetch stops on a dead login or
# on a setting, so a `sop` reading from it stops too rather than show its cache.
UPSTREAM_LOGIN_REJECTED = "wordpress_login_rejected"
UPSTREAM_SETUP_ERROR = "setup_error"

PARSELY_HAS_NO_STORE = (
    "Parse.ly counts traffic, not a store's orders. Set SOP_VIEW=stats, or "
    "SOP_SOURCE=direct to read a WooCommerce store from WordPress.com."
)
ONLY_PARSELY_HAS_POSTS = (
    "The posts screen shows Parse.ly's top posts. Set SOP_VIEW=stats, or "
    "SOP_SOURCE=parsely if the site uses Parse.ly."
)
# Parse.ly's own totals leave Apple News out by default.
APPLE_NEWS_CHANNELS = frozenset({"apln", "apln-rta"})
TOP_POSTS = 5


class SnapshotUnavailable(RuntimeError):
    """No fresh or cached snapshot can be returned."""


class ApiShapeError(RuntimeError):
    """An answer contradicted the API's recorded contract."""


@dataclass(frozen=True, kw_only=True)
class SnapshotService:
    """Cache policy around a callable that performs I/O."""

    cache: SnapshotCache
    fetch: Callable[[], StatsSnapshot]
    # The days a snapshot must have. A cache from before SOP_SERIES_DAYS was
    # raised has fewer, so it is not reused however young.
    days: int = 1

    def get_snapshot(self, *, max_age: float = 0) -> StatsSnapshot:
        try:
            cached = self.cache.load()
        except CacheError as error:
            # The next successful fetch replaces it, so it must not stop every
            # command.
            LOGGER.warning("Ignoring unreadable snapshot cache: %s", error)
            cached = None
        if (
            cached is not None
            and len(cached.series) >= self.days
            and self.cache.is_fresh(cached, max_age=max_age)
        ):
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
    if config.source == "parsely":
        return site_key(config.parsely_site_id or "") + "+parsely"
    key = site_key(config.site or "")
    return f"{key}+store" if config.commerce else key


def build_service(config: Config) -> SnapshotService:
    cache = SnapshotCache(config.cache_dir, key=cache_key(config))
    if config.source == "url":
        refusal = source_url_refusal(config)
        if refusal is not None:
            raise ConfigError(refusal)
        return SnapshotService(
            cache=cache,
            fetch=lambda: _fetch_from_url(config),
            days=PERIODS[config.period],
        )

    refusal = period_refusal(config)
    if refusal is not None:
        raise ConfigError(refusal)
    if config.source == "parsely":
        require(config, "parsely_site_id", "parsely_api_secret", "parsely_time_zone")
        if config.commerce:
            raise ConfigError(PARSELY_HAS_NO_STORE)
        parsely = ParselyClient(
            site_id=config.parsely_site_id or "",
            secret=config.parsely_api_secret or "",
        )
        return SnapshotService(
            cache=cache,
            fetch=lambda: snapshot_from_parsely(
                parsely, config=config, finished=finished_days(cache)
            ),
            days=config.series_days,
        )

    if config.view == "posts":
        raise ConfigError(ONLY_PARSELY_HAS_POSTS)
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
        days=config.series_days,
    )


def period_refusal(config: Config) -> str | None:
    """Why the figures cannot cover SOP_PERIOD, or None if they can. They add up
    the days of the chart, which another `sop serve` fetches for itself."""

    days = PERIODS[config.period]
    if config.source == "url" or config.series_days >= days:
        return None
    return (
        f"The last {days} days need as many days of numbers. Set SOP_SERIES_DAYS "
        f"to {days} or more, or choose a shorter period."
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


def snapshot_from_parsely(
    client: ParselyClient,
    *,
    config: Config,
    finished: Mapping[date, DayPoint],
    now: datetime | None = None,
) -> StatsSnapshot:
    """Today, yesterday, the daily series, and each period's top posts. Every
    day is asked for by itself: Parse.ly totals a period, and has no daily
    endpoint. The days in `finished` are not asked for again."""

    # No answer names the site's day or its time zone, so PARSELY_TIME_ZONE
    # says which day is today and what the footer's clock reads.
    fetched_at = now or datetime.now(UTC)
    site_clock = fetched_at.astimezone(ZoneInfo(config.parsely_time_zone or ""))
    site_today = site_clock.date()
    utc_offset = site_clock.utcoffset()
    assert utc_offset is not None

    def point(day: date) -> DayPoint:
        return DayPoint(
            date=day,
            views=parse_channel_views(client.channels(day)),
            visitors=None,
            engaged_minutes=parse_engaged_minutes(client.sections(day)),
        )

    today = point(site_today)
    posts = {
        period: parse_top_posts(
            client.posts(
                site_today - timedelta(days=days - 1), site_today, limit=TOP_POSTS
            )
        )
        for period, days in PERIODS.items()
    }
    yesterday = point(site_today - timedelta(days=1))
    if not (today.views or yesterday.views):
        # Parse.ly also answers a request it did not understand with nothing.
        # Only asking for the earlier days again tells that from two quiet days.
        finished = {}
    earlier = [
        site_today - timedelta(days=ago) for ago in range(config.series_days - 1, 1, -1)
    ]
    series = [finished.get(day) or point(day) for day in earlier]
    series += [yesterday, today]
    # A short chart may be quiet all through, so the top posts of the last 30 days
    # count as traffic too.
    if not any(day.views for day in series) and not any(posts.values()):
        raise ApiShapeError(
            f"Parse.ly has no traffic for this site on any of {len(series)} days. "
            "Check that PARSELY_SITE_ID is written exactly as your Parse.ly "
            "dashboard shows it."
        )

    site_id = config.parsely_site_id or ""
    return StatsSnapshot(
        schema=SCHEMA,
        site=SiteRef(id=None, name=site_id, url=f"https://{site_id}"),
        fetched_at=fetched_at.astimezone(UTC),
        date=site_today,
        utc_offset=utc_offset,
        today=_day_totals(today),
        yesterday=_day_totals(yesterday),
        series=series[-config.series_days :],
        commerce=None,
        source="parsely",
        posts=posts,
    )


def _day_totals(day: DayPoint) -> Totals:
    return Totals(
        views=day.views,
        visitors=day.visitors,
        likes=None,
        comments=None,
        engaged_minutes=day.engaged_minutes,
    )


def finished_days(cache: SnapshotCache) -> dict[date, DayPoint]:
    """The cached counts of the days that had ended at least a day before the
    cache's fetch, late enough that Parse.ly had finished counting them. A day
    without views may have been an empty answer, so it is asked for again."""

    try:
        cached = cache.load()
    except CacheError:
        # `get_snapshot` has already said so.
        return {}
    if cached is None:
        return {}
    last = cached.date - timedelta(days=2)
    return {
        point.date: point
        for point in cached.series
        if point.date <= last and point.views
    }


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


def parse_channel_views(channels: list[Any]) -> int:
    """A day's views over every channel but Apple News. A day without traffic
    has no channels."""

    where = "analytics/channels"
    views = 0
    for row in channels:
        name = row.get("channel") if isinstance(row, dict) else None
        if not isinstance(name, str):
            raise ApiShapeError(f"{where} has a row without a channel.")
        if name not in APPLE_NEWS_CHANNELS:
            views += _count(_metrics(row, where).get("views"), f"{where} views")
    return views


def parse_engaged_minutes(sections: list[Any]) -> float:
    """A day's engaged minutes over its sections: every post is in exactly one.
    A section nobody engaged with has no row."""

    where = "analytics/sections"
    minutes = sum(
        _amount(_metrics(row, where).get("engaged_minutes"), f"{where} engaged_minutes")
        for row in sections
    )
    return round(minutes, 2)


def parse_top_posts(posts: list[Any]) -> list[TopPost]:
    where = "analytics/posts"
    top = []
    for row in posts:
        views = _count(_metrics(row, where).get("views"), f"{where} views")
        title = row.get("title")
        # One line, whatever the spacing in the page's own title.
        words = title.split() if isinstance(title, str) else []
        top.append(TopPost(title=" ".join(words) or "(no title)", views=views))
    return top


def _metrics(row: Any, where: str) -> dict[str, Any]:
    metrics = row.get("metrics") if isinstance(row, dict) else None
    if not isinstance(metrics, dict):
        raise ApiShapeError(f"{where} has a row without metrics.")
    return metrics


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
