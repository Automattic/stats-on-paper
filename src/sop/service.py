"""Build and refresh ``StatsSnapshot`` objects."""

from __future__ import annotations

import ipaddress
import logging
import socket
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta, timezone
from hashlib import sha256
from typing import Any
from urllib.parse import urlparse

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


# What `sop serve` answers, with status 502, when WordPress.com rejects its own
# token, so a `sop` reading from it can raise an authentication error too.
UPSTREAM_LOGIN_REJECTED = "wordpress_login_rejected"
# What it answers, also with 502, when its fetch stops on a setting that needs
# changing there, such as a store login refused for orders: that holds until
# someone changes it, so a reader must not hide it behind its own cache.
UPSTREAM_SETUP_ERROR = "setup_error"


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
    ) -> None:
        self.cache = cache
        self.fetch = fetch

    def get_snapshot(self, *, max_age: float = 0) -> StatsSnapshot:
        try:
            cached = self.cache.load()
        except CacheError as error:
            # A file an older build wrote, or a half-written one, must not stop
            # every command; the next successful fetch replaces it.
            LOGGER.warning("Ignoring unreadable snapshot cache: %s", error)
            cached = None
        if cached is not None and self.cache.is_fresh(cached, max_age=max_age):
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
                    "at %s %s: %s",
                    f"{cached.site_fetched_at:%Y-%m-%d %H:%M}",
                    zone_label(cached.utc_offset),
                    error,
                )
                return cached
            raise SnapshotUnavailable(
                f"Could not fetch stats and no cached snapshot exists: {error}"
            ) from error

        self.cache.save(fresh)
        return fresh


def cache_key(config: Config) -> str:
    """Name the cache after where its numbers come from.

    Changing WPCOM_SITE or SOP_SOURCE_URL then starts a new file, so a failed
    first fetch can never answer, or push to a TRMNL, with another site's
    numbers. A site name stays readable; a URL is hashed.

    A store's snapshot is kept apart too, under a name no site key can take,
    since `site_key` never writes a "+": a setup without SOP_COMMERCE never
    answers with the store's sales, and one with it never falls back to a
    snapshot without them.
    """

    if config.source == "url":
        source_url = config.source_url or ""
        return "url-" + sha256(source_url.encode("utf-8")).hexdigest()[:12]
    key = site_key(config.site or "")
    return f"{key}+store" if config.commerce else key


def build_service(config: Config) -> SnapshotService:
    cache = SnapshotCache(config.cache_dir, key=cache_key(config))
    if config.source == "url":
        if not config.source_url:
            raise SnapshotUnavailable("SOP_SOURCE=url requires SOP_SOURCE_URL.")
        source_url = config.source_url
        refusal = source_url_refusal(config)
        if refusal is not None:
            raise ConfigError(refusal)
        return SnapshotService(
            cache=cache,
            fetch=lambda: _fetch_from_url(source_url, token=config.serve_token),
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
    )


def source_url_refusal(config: Config) -> str | None:
    """Why SOP_SOURCE_URL may not be fetched as configured, or None if it may.

    `sop check` asks the same question, so it never calls ready a setup that
    `sop push` refuses.
    """

    unusable = (
        "SOP_SOURCE_URL must be the other sop serve's whole address, starting "
        "with http:// or https://, such as http://192.168.1.20:5000, with no "
        "? or # part."
    )
    parsed = urlparse(config.source_url or "")
    try:
        # Reading the port checks it: one that is not a number fails every
        # request.
        _ = parsed.port
    except ValueError:
        return unusable
    # A query or fragment would swallow the path `sop push` adds.
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.query
        or parsed.fragment
    ):
        return unusable
    if parsed.username is not None or parsed.password is not None:
        # The address is printed by `sop check` and in errors, so the
        # refusal never repeats it.
        return (
            "SOP_SOURCE_URL must not hold a user name or password: `sop check` "
            "and its errors print the address. Use SOP_SERVE_TOKEN instead."
        )
    if config.serve_token and not _stays_private(config.source_url or ""):
        return (
            "SOP_SOURCE_URL must start with https://, or name an address on "
            "this network such as http://192.168.1.20:5000: SOP_SERVE_TOKEN "
            "would otherwise cross the internet in plain text."
        )
    return None


def _stays_private(url: str) -> bool:
    """Whether a header sent to `url` is encrypted or stays on this network.

    localhost, and a name ending in .local, are looked up on this machine or
    network. Any other name may resolve to anywhere, one with no dot too: the
    system may add its search domain to it.
    """

    parsed = urlparse(url)
    if parsed.scheme == "https":
        return True
    host = parsed.hostname or ""
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        # The system also reads a bare number, such as 134744072, or a hex
        # one as an IPv4 address.
        packed = socket.inet_aton(host)
    except OSError:
        return host == "localhost" or host.endswith(".local")
    return not ipaddress.ip_address(packed).is_global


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

    # Asked for no day, WordPress.com answers for the site's own today and
    # names it, in the UTC offset it counts the site's days in.
    today_payload = client.summary()
    site_today = _summary_day(today_payload)
    utc_offset = _summary_utc_offset(today_payload)
    site_yesterday = site_today - timedelta(days=1)
    # The footer dates the frame by the fetch time on the site's clock, so the
    # time is taken once the day is named and kept within that day: a fetch
    # begun before the site's midnight and answered after it, or a clock a few
    # seconds off, would otherwise print the other day beside these numbers.
    day_starts = datetime.combine(site_today, time(), tzinfo=timezone(utc_offset))
    current = min(
        max(now or datetime.now(UTC), day_starts),
        day_starts + timedelta(days=1, seconds=-1),
    )

    today = parse_summary(today_payload)
    yesterday_payload = client.summary(date=site_yesterday.isoformat())
    # Each answer names the days it covers; one for another day would put its
    # numbers under this day's.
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
    later = [point.date for point in series if point.date > site_today]
    if later:
        raise ApiShapeError(
            f"stats/visits answered {min(later).isoformat()}, after "
            f"{site_today.isoformat()}, the day it was asked to end on."
        )

    commerce: Commerce | None = None
    if config.commerce:
        try:
            orders = client.commerce_orders(
                date=site_today.isoformat(), quantity=config.series_days
            )
        # These answers hold until a setting or the login changes, so they
        # stop the command: falling back to the cache would only hide them
        # under an old frame.
        except AuthenticationError as error:
            # The stats calls just worked with this login, so it is not dead;
            # WordPress.com's orders endpoint refuses a login that reads only
            # stats.
            if config.oauth_scope == "stats":
                cause = (
                    "A login made with WPCOM_SCOPE=stats reads only stats: set "
                    "WPCOM_SCOPE=site in .env and run `sop login` again."
                )
            else:
                cause = (
                    "Run `sop login` again as an administrator or shop manager "
                    "of the store."
                )
            raise ConfigError(
                "WordPress.com accepted this login for stats but refused it for "
                f"orders. {cause} If the site has no WooCommerce store, set "
                "SOP_COMMERCE=false and SOP_VIEW=stats instead."
            ) from error
        except NoStoreData as error:
            if error.code == "woocommerce_stats_error":
                # WooCommerce's own permission check passed before this, so
                # logging in again would not help.
                advice = (
                    "WordPress.com has no WooCommerce data for this site, which "
                    "reaches it through Jetpack. If the site has no store, set "
                    "SOP_COMMERCE=false and SOP_VIEW=stats."
                )
            else:
                advice = (
                    "This login may not read the store's data. If the site has "
                    "no WooCommerce store, set SOP_COMMERCE=false and "
                    "SOP_VIEW=stats. If it has one, run `sop login` again as an "
                    "administrator or shop manager whose WordPress.com account "
                    "is connected to the site through Jetpack."
                )
            raise ConfigError(f"{error} {advice}") from error
        commerce = parse_commerce(orders, expected_date=site_today)

    return StatsSnapshot(
        schema=SCHEMA,
        site=site,
        fetched_at=current.astimezone(UTC),
        date=site_today,
        utc_offset=utc_offset,
        today=today,
        yesterday=yesterday,
        series=sorted(series, key=lambda point: point.date),
        commerce=commerce,
        source="wpcom",
    )


def _summary_day(payload: dict[str, Any]) -> date:
    value = payload.get("date")
    wrong = ApiShapeError(f"stats/summary date {value!r} is not a YYYY-MM-DD day.")
    if not isinstance(value, str):
        raise wrong
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise wrong from error


def _summary_utc_offset(payload: dict[str, Any]) -> timedelta:
    try:
        return parse_utc_offset(payload.get("utc_offset"))
    except ValueError as error:
        raise ApiShapeError(f"stats/summary utc_offset: {error}.") from error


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
    """Parse the daily orders and sales; today is the row for `expected_date`.

    Rows are sorted by date before that row is taken, mirroring what
    `snapshot_from_client` does for the visits series, so the parser and the
    wire reader agree on ordering. The requested day must be present: this
    endpoint has never been captured live, and taking whatever row came last
    would silently label yesterday's orders as today's.
    """

    fields = payload.get("fields")
    data = payload.get("data")
    required = ("period", "orders", "total_sales", "currency")
    if (
        not isinstance(fields, list)
        or not all(isinstance(field, str) for field in fields)
        or not set(required).issubset(fields)
    ):
        raise ApiShapeError(
            "stats/orders fields must include period, orders, total_sales, "
            "and currency."
        )
    if not isinstance(data, list) or not data:
        raise ApiShapeError("stats/orders response is missing data.")
    period_index, orders_index, sales_index, currency_index = (
        fields.index(field) for field in required
    )

    rows: list[DayOrders] = []
    currencies: set[str] = set()
    for row_index, row in enumerate(data):
        if not isinstance(row, list) or len(row) <= max(
            period_index, orders_index, sales_index, currency_index
        ):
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
        try:
            currencies.add(parse_currency(row[currency_index]))
        except ValueError as error:
            raise ApiShapeError(f"stats/orders currency {error}.") from error
        rows.append(
            DayOrders(
                date=period,
                orders=_row_integer(row[orders_index], "orders", row_index),
                sales=_row_amount(row[sales_index], "total_sales", row_index),
            )
        )
    if len(currencies) > 1:
        # WordPress.com stamps every row with the store's one currency; two
        # would mean sales that cannot be drawn on one axis.
        raise ApiShapeError(
            f"stats/orders names more than one currency: "
            f"{', '.join(sorted(currencies))}."
        )
    _one_row_per_day([row.date for row in rows], endpoint="stats/orders")
    rows.sort(key=lambda row: row.date)
    if rows[-1].date != expected_date:
        raise ApiShapeError(
            f"stats/orders does not cover {expected_date.isoformat()}; "
            f"its latest day is {rows[-1].date.isoformat()}."
        )
    return Commerce(
        orders=rows[-1].orders,
        sales=rows[-1].sales,
        currency=currencies.pop(),
        series=rows,
    )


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
        # A setting on this side, not a WordPress.com login: a `sop serve`
        # reading from that server passes it on as one.
        raise ConfigError(
            f"The snapshot server at {url} refused SOP_SERVE_TOKEN "
            f"({response.status_code}). Set it in .env to the token that "
            "server's sop serve uses."
        )
    if response.status_code == 502 and error_code(response) == UPSTREAM_SETUP_ERROR:
        raise ConfigError(
            f"The snapshot server at {url} stopped on a setting that needs "
            "changing there; its log says which. Run `sop check` on that machine."
        )
    if response.status_code == 502 and error_code(response) == UPSTREAM_LOGIN_REJECTED:
        raise AuthenticationError(
            f"The snapshot server at {url} can no longer read stats: WordPress.com "
            "rejected its login. Run `sop login` on that machine, then restart "
            "its `sop serve`, which reads the login only when it starts."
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


def _row_amount(value: object, field: str, row_index: int) -> float:
    if not is_finite_number(value):
        raise ApiShapeError(f"API data row {row_index} field {field} is not a number.")
    if value < 0:
        raise ApiShapeError(
            f"API data row {row_index} field {field} must not be negative."
        )
    return float(value)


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
