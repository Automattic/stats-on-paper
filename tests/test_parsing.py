from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from sop.client import (
    AuthenticationError,
    NoStoreData,
    ResponseError,
    TransientClientError,
)
from sop.config import Config, ConfigError
from sop.models import Commerce, DayOrders, SiteRef, Totals
from sop.service import (
    ApiShapeError,
    parse_commerce,
    parse_summary,
    parse_visits,
    site_from_token,
    snapshot_from_client,
)


def load_fixture(directory: Path, name: str) -> dict[str, Any]:
    payload = json.loads((directory / name).read_text())
    assert isinstance(payload, dict)
    return payload


def test_each_endpoint_parser(fixture_dir: Path) -> None:
    today = parse_summary(load_fixture(fixture_dir, "summary-today.json"))
    visits = parse_visits(load_fixture(fixture_dir, "visits.json"))
    commerce = parse_commerce(
        load_fixture(fixture_dir, "commerce-orders.json"),
        expected_date=date(2026, 7, 27),
    )

    assert today == Totals(1842, 1206, 31, 8)
    assert [point.views for point in visits] == [1888, 1512, 1630, 1842]
    assert commerce == Commerce(
        orders=14,
        sales=546.0,
        currency="USD",
        series=[
            DayOrders(date=date(2026, 7, 26), orders=9, sales=371.5),
            DayOrders(date=date(2026, 7, 27), orders=14, sales=546.0),
        ],
    )


def test_site_from_token_reads_the_granted_blog() -> None:
    """The token response names the blog; a string id is accepted, and a mapped
    domain keeps the configured name rather than the internal *.wordpress.com."""
    assert site_from_token(
        {"blog_id": "123456789", "blog_url": "https://northstar.test"},
        configured_site="northstar.test",
    ) == SiteRef(id=123456789, name="northstar.test", url="https://northstar.test")

    assert site_from_token(
        {"blog_id": "9288856", "blog_url": "http://internal.wordpress.com"},
        configured_site="pretty.example.com",
    ) == SiteRef(
        id=9288856, name="pretty.example.com", url="https://pretty.example.com"
    )


def _config(tmp_path: Path) -> Config:
    return Config(
        client_id=None,
        client_secret=None,
        site="example.com",
        oauth_scope="stats",
        redirect_uri="http://localhost/callback",
        token_path=tmp_path / "token.json",
        cache_dir=tmp_path,
        series_days=30,
        poll_interval_seconds=600,
        source="direct",
        source_url=None,
        serve_token=None,
        commerce=True,
        view="stats",
        panel=None,
        trmnl_webhook_url=None,
    )


def test_snapshot_assembly_uses_site_dates(fixture_dir: Path, tmp_path: Path) -> None:
    class FakeClient:
        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            if date is None:
                return load_fixture(fixture_dir, "summary-today.json")
            assert date == "2026-07-26"
            return load_fixture(fixture_dir, "summary-yesterday.json")

        def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
            assert date == "2026-07-27"
            assert quantity == 30
            return load_fixture(fixture_dir, "visits.json")

        def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
            assert date == "2026-07-27"
            assert quantity == 30
            return load_fixture(fixture_dir, "commerce-orders.json")

    config = _config(tmp_path)
    current = datetime(2026, 7, 27, 12, 34, 56, tzinfo=UTC)

    snapshot = snapshot_from_client(
        FakeClient(),  # type: ignore[arg-type]
        config=config,
        site=SiteRef(id=123456789, name="example.com", url="https://example.com"),
        now=current,
    )

    assert snapshot.site.id == 123456789
    assert snapshot.today.views == 1842
    assert snapshot.yesterday.views == 1630
    assert snapshot.fetched_at == current
    assert (snapshot.date, snapshot.utc_offset) == (
        date(2026, 7, 27),
        timedelta(hours=2),
    )
    assert snapshot.commerce.orders == 14
    assert "all_time" not in snapshot.to_public_json(), "nothing draws it"


def test_parsers_reject_negative_counts(fixture_dir: Path) -> None:
    """A negative count, or a day reported twice, fails loudly."""
    summary = load_fixture(fixture_dir, "summary-today.json")
    summary["visitors"] = -1
    with pytest.raises(ApiShapeError, match="visitors must not be negative"):
        parse_summary(summary)

    visits = load_fixture(fixture_dir, "visits.json")
    visits["data"][0][visits["fields"].index("views")] = -3
    with pytest.raises(ApiShapeError, match="row 0 field views must not be negative"):
        parse_visits(visits)

    visits = load_fixture(fixture_dir, "visits.json")
    visits["data"].append(list(visits["data"][-1]))
    with pytest.raises(ApiShapeError, match="more than one 2026-07-27"):
        parse_visits(visits)


def test_commerce_parser_enforces_its_contract() -> None:
    """Today is the row for the requested day, found after sorting.

    The orders endpoint has never been captured live, so a response that omits
    the requested day or repeats a day is a contract violation, not something
    to paper over by taking whatever row came last.
    """
    fields = ["period", "orders", "total_sales", "currency"]
    unsorted = {
        "fields": fields,
        "data": [["2026-07-27", 14, 546, "EUR"], ["2026-07-26", 9, 371.5, "EUR"]],
    }
    commerce = parse_commerce(unsorted, expected_date=date(2026, 7, 27))
    assert (commerce.orders, commerce.sales, commerce.currency) == (14, 546, "EUR")
    assert [row.orders for row in commerce.series] == [9, 14]
    assert [row.sales for row in commerce.series] == [371.5, 546]

    missing_today = {"fields": fields, "data": [["2026-07-26", 9, 371.5, "EUR"]]}
    with pytest.raises(ApiShapeError, match="does not cover 2026-07-27"):
        parse_commerce(missing_today, expected_date=date(2026, 7, 27))

    repeated = {
        "fields": fields,
        "data": [
            ["2026-07-26", 2, 80, "EUR"],
            ["2026-07-26", 8, 300, "EUR"],
            ["2026-07-27", 7, 260, "EUR"],
        ],
    }
    with pytest.raises(ApiShapeError, match="more than one 2026-07-26"):
        parse_commerce(repeated, expected_date=date(2026, 7, 27))

    # Sales and the currency they are counted in are part of the contract.
    no_sales = {"fields": ["period", "orders"], "data": [["2026-07-27", 14]]}
    with pytest.raises(ApiShapeError, match="must include period, orders, total_sales"):
        parse_commerce(no_sales, expected_date=date(2026, 7, 27))
    # A field that is not a name is a changed answer, like any other, so the
    # cached frame is shown instead.
    odd_fields = {"fields": [*fields, {"name": "tax"}], "data": []}
    with pytest.raises(ApiShapeError, match="must include period, orders, total_sales"):
        parse_commerce(odd_fields, expected_date=date(2026, 7, 27))
    for sales, problem in (
        (-5, "must not be negative"),
        ("546", "is not a number"),
        # Python reads NaN and 1e400 (infinity) from JSON; the cache would
        # then refuse the snapshot, and drawing it would fail.
        (float("nan"), "is not a number"),
        (float("inf"), "is not a number"),
        # A whole number too large for a float, as JSON may carry.
        (10**310, "is not a number"),
    ):
        wrong = {"fields": fields, "data": [["2026-07-27", 14, sales, "EUR"]]}
        with pytest.raises(ApiShapeError, match=f"total_sales {problem}"):
            parse_commerce(wrong, expected_date=date(2026, 7, 27))
    two_currencies = {
        "fields": fields,
        "data": [["2026-07-26", 9, 371.5, "EUR"], ["2026-07-27", 14, 546, "USD"]],
    }
    with pytest.raises(ApiShapeError, match="more than one currency"):
        parse_commerce(two_currencies, expected_date=date(2026, 7, 27))
    no_code = {"fields": fields, "data": [["2026-07-27", 14, 546, "$"]]}
    with pytest.raises(ApiShapeError, match="currency '\\$' is not"):
        parse_commerce(no_code, expected_date=date(2026, 7, 27))


def test_a_fetch_without_the_orders_it_was_asked_for_fails(
    fixture_dir: Path, tmp_path: Path
) -> None:
    """SOP_COMMERCE=true asks for orders, so a fetch that cannot read them
    fails as a whole, and the last snapshot, orders included, is shown with
    its own age. A login refused for orders alone is not a dead login: the
    stats calls just worked with it, and it may read only stats. That, and a
    site without store data, hold until a setting changes, so they stop the
    command and say which, where an old frame would only hide them."""

    class OrdersFail:
        def __init__(self, error: Exception) -> None:
            self.error = error

        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            if date is None:
                return load_fixture(fixture_dir, "summary-today.json")
            return load_fixture(fixture_dir, "summary-yesterday.json")

        def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
            return load_fixture(fixture_dir, "visits.json")

        def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
            raise self.error

    site = SiteRef(id=1, name="example.com", url="https://example.com")
    now = datetime(2026, 7, 27, 12, 0, tzinfo=UTC)
    for failure in (
        ResponseError("WordPress.com returned 404."),
        ApiShapeError("stats/orders response is missing data."),
        TransientClientError("WordPress.com returned 503"),
    ):
        with pytest.raises(type(failure)):
            snapshot_from_client(
                OrdersFail(failure),  # type: ignore[arg-type]
                config=_config(tmp_path),
                site=site,
                now=now,
            )

    refused = AuthenticationError(
        "WordPress.com rejected the token (403). Run `sop login` again."
    )
    with pytest.raises(ConfigError, match="WPCOM_SCOPE=site") as raised:
        snapshot_from_client(
            OrdersFail(refused),  # type: ignore[arg-type]
            config=_config(tmp_path),
            site=site,
            now=now,
        )
    assert "sop login" in str(raised.value), "a stats-only login reads no orders"
    assert "SOP_COMMERCE=false" in str(raised.value), "the way out without a store"

    # A login already made with WPCOM_SCOPE=site is not told to set it.
    with pytest.raises(ConfigError, match="SOP_COMMERCE=false") as raised:
        snapshot_from_client(
            OrdersFail(refused),  # type: ignore[arg-type]
            config=replace(_config(tmp_path), oauth_scope="site"),
            site=site,
            now=now,
        )
    assert "WPCOM_SCOPE" not in str(raised.value)
    assert "administrator or shop manager" in str(raised.value)

    def no_store_message(status: int, code: str) -> str:
        with pytest.raises(ConfigError, match="SOP_COMMERCE=false") as raised:
            snapshot_from_client(
                OrdersFail(NoStoreData(status, code)),  # type: ignore[arg-type]
                config=_config(tmp_path),
                site=site,
                now=now,
            )
        message = str(raised.value)
        assert f"{status} ({code})" in message
        assert "SOP_VIEW=stats" in message
        return message

    # The site has no store data: the login passed WooCommerce's own check,
    # so logging in again would not help.
    unsynced = no_store_message(503, "woocommerce_stats_error")
    assert "sop login" not in unsynced
    # The login is not one the store's Jetpack connection knows as a manager.
    unmanaged = no_store_message(400, "woocommerce_unauthorized_access")
    assert "sop login" in unmanaged
    assert "administrator or shop manager" in unmanaged


def test_the_sites_day_is_the_one_wordpress_com_names(tmp_path: Path) -> None:
    """Asked for no day, WordPress.com answers for the site's own today and
    names it, with the offset it counts the site's days in. At 22:30 UTC a
    site at UTC+3 is already on the 28th: its numbers and orders are the
    28th's, with no setting on this side to get wrong. The chart is asked to
    end on that day too, so a fetch that crosses the site's midnight cannot
    draw the next day's bar under this day's figures."""
    asked: list[str | None] = []
    views = {"2026-07-28": 12, "2026-07-27": 1842}

    class SiteAtPlusThree:
        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            asked.append(date)
            day = date or "2026-07-28"
            return {
                "date": day,
                "period": "day",
                "utc_offset": "+03:00",
                "views": views[day],
                "visitors": 5,
                "likes": 0,
                "comments": 0,
            }

        def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
            asked.append(f"visits {date}")
            return {
                "fields": ["period", "views", "visitors"],
                "data": [["2026-07-27", 1842, 1206], ["2026-07-28", 12, 5]],
            }

        def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
            asked.append(f"orders {date}")
            return {
                "fields": ["period", "orders", "total_sales", "currency"],
                "data": [[date, 1, 25.0, "USD"]],
            }

    site = SiteRef(id=1, name="example.com", url="https://example.com")
    now = datetime(2026, 7, 27, 22, 30, tzinfo=UTC)

    snapshot = snapshot_from_client(
        SiteAtPlusThree(),  # type: ignore[arg-type]
        config=_config(tmp_path),
        site=site,
        now=now,
    )
    assert asked == [None, "2026-07-27", "visits 2026-07-28", "orders 2026-07-28"]
    assert (snapshot.today.views, snapshot.yesterday.views) == (12, 1842)
    assert (snapshot.date, snapshot.utc_offset) == (
        date(2026, 7, 28),
        timedelta(hours=3),
    )


def test_a_fetch_is_dated_on_the_day_wordpress_com_names(tmp_path: Path) -> None:
    """The footer dates the frame by its fetch time on the site's clock. A
    fetch begun just before the site's midnight and answered after it, or a
    clock a few seconds off, must not print the other day beside these
    numbers."""

    class SiteAtPlusTwo:
        def __init__(self, day: str) -> None:
            self.day = day

        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            return {
                "date": date or self.day,
                "period": "day",
                "utc_offset": "+02:00",
                "views": 1,
                "visitors": 1,
                "likes": 0,
                "comments": 0,
            }

        def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
            return {"fields": ["period", "views", "visitors"], "data": [[date, 1, 1]]}

        def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
            return {
                "fields": ["period", "orders", "total_sales", "currency"],
                "data": [[date, 0, 0.0, "USD"]],
            }

    site = SiteRef(id=1, name="example.com", url="https://example.com")
    plus_two = timezone(timedelta(hours=2))
    for clock, named, dated in (
        # 23:59:50 here, but WordPress.com has already begun the 28th.
        (
            datetime(2026, 7, 27, 21, 59, 50, tzinfo=UTC),
            "2026-07-28",
            datetime(2026, 7, 28, 0, 0, tzinfo=plus_two),
        ),
        # 00:00:05 here, but WordPress.com answered for the 27th.
        (
            datetime(2026, 7, 27, 22, 0, 5, tzinfo=UTC),
            "2026-07-27",
            datetime(2026, 7, 27, 23, 59, 59, tzinfo=plus_two),
        ),
        (
            datetime(2026, 7, 27, 10, 0, tzinfo=UTC),
            "2026-07-27",
            datetime(2026, 7, 27, 12, 0, tzinfo=plus_two),
        ),
    ):
        snapshot = snapshot_from_client(
            SiteAtPlusTwo(named),  # type: ignore[arg-type]
            config=_config(tmp_path),
            site=site,
            now=clock,
        )

        assert snapshot.site_fetched_at == dated
        assert snapshot.site_fetched_at.date() == snapshot.date


def test_an_answer_for_another_day_fails_the_fetch(
    fixture_dir: Path, tmp_path: Path
) -> None:
    """Every call after the first is asked for a day, and each answer names
    the days it covers. Yesterday's figures answered with today's, or a chart
    running past today, would put one day's numbers under another's, so the
    fetch fails and the cached frame is shown instead."""
    today = load_fixture(fixture_dir, "summary-today.json")
    yesterday = load_fixture(fixture_dir, "summary-yesterday.json")
    visits = load_fixture(fixture_dir, "visits.json")
    tomorrow = {**visits, "data": [*visits["data"], ["2026-07-28", 3, 2]]}

    class Client:
        def __init__(self, yesterday: dict[str, Any], visits: dict[str, Any]):
            self.yesterday = yesterday
            self.series = visits

        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            return today if date is None else self.yesterday

        def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
            return self.series

    for wrong_yesterday, wrong_visits, message in (
        (today, visits, "stats/summary answered 2026-07-27"),
        (yesterday, tomorrow, "stats/visits answered 2026-07-28"),
    ):
        with pytest.raises(ApiShapeError, match=message):
            snapshot_from_client(
                Client(wrong_yesterday, wrong_visits),  # type: ignore[arg-type]
                config=replace(_config(tmp_path), commerce=False),
                site=SiteRef(id=1, name="example.com", url="https://example.com"),
                now=datetime(2026, 7, 27, 12, 0, tzinfo=UTC),
            )


def test_a_summary_that_does_not_name_its_day_fails_the_fetch(
    fixture_dir: Path, tmp_path: Path
) -> None:
    """Without the day and its offset, nothing says which day `today` is or
    when it ends, so the fetch fails rather than guessing."""

    class Client:
        def __init__(self, summary: dict[str, Any]) -> None:
            self.answer = summary

        def summary(self, *, date: str | None = None) -> dict[str, Any]:
            return self.answer

    for key, wrong in (
        ("date", None),
        ("date", "27/07/2026"),
        ("utc_offset", None),
        ("utc_offset", 2),
    ):
        summary = {**load_fixture(fixture_dir, "summary-today.json"), key: wrong}
        with pytest.raises(ApiShapeError, match=f"stats/summary {key}"):
            snapshot_from_client(
                Client(summary),  # type: ignore[arg-type]
                config=_config(tmp_path),
                site=SiteRef(id=1, name="example.com", url="https://example.com"),
                now=datetime(2026, 7, 27, 12, 0, tzinfo=UTC),
            )
