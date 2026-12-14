"""Turning WordPress.com's answers into a snapshot."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from sop.client import AuthenticationError, NoStoreData, TransientClientError
from sop.config import Config, ConfigError, load_config
from sop.models import Commerce, DayOrders, SiteRef, StatsSnapshot, Totals
from sop.service import (
    ApiShapeError,
    parse_commerce,
    parse_summary,
    parse_visits,
    site_from_token,
    snapshot_from_client,
)

TODAY = "2026-07-27"
VISITS = ["period", "views", "visitors"]
ORDERS = ["period", "orders", "total_sales", "currency"]
PLUS_THREE = timezone(timedelta(hours=3))


def summary(day: str) -> dict[str, Any]:
    """A day's summary at UTC+3, whose views are its day of the month."""
    return {
        "date": day,
        "utc_offset": "+03:00",
        "views": int(day[-2:]),
        "visitors": 1,
        "likes": 0,
        "comments": 0,
    }


def table(fields: list[Any], *rows: list[Any]) -> dict[str, Any]:
    return {"fields": fields, "data": list(rows)}


class FakeSite:
    """WordPress.com for one site; `answers` replace, or raise, its own."""

    def __init__(self, day: str = TODAY, **answers: Any) -> None:
        self.day = day
        self.answers = answers
        self.asked: list[str] = []

    def _answer(self, request: str, default: dict[str, Any]) -> dict[str, Any]:
        answer = self.answers.get(request, default)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def summary(self, *, date: str | None = None) -> dict[str, Any]:
        self.asked.append(f"summary {date}")
        if date is None:
            return self._answer("today", summary(self.day))
        return self._answer("yesterday", summary(date))

    def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
        self.asked.append(f"visits {date} {quantity}")
        return self._answer("visits", table(VISITS, [date, 5, 3]))

    def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
        self.asked.append(f"orders {date} {quantity}")
        return self._answer("orders", table(ORDERS, [date, 2, 25.0, "USD"]))


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.setenv("SOP_VIEW", "commerce")
    monkeypatch.delenv("SOP_SERIES_DAYS", raising=False)
    return load_config()


def fetch(
    site: FakeSite,
    config: Config,
    now: datetime = datetime(2026, 7, 27, 12, tzinfo=UTC),
) -> StatsSnapshot:
    return snapshot_from_client(
        site,  # type: ignore[arg-type]
        config=config,
        site=SiteRef(id=1, name="example.com", url="https://example.com"),
        now=now,
    )


def test_each_endpoint_parser(fixture_dir: Path) -> None:
    def load(name: str) -> dict[str, Any]:
        payload: dict[str, Any] = json.loads((fixture_dir / name).read_text())
        return payload

    assert parse_summary(load("summary-today.json")) == Totals(1842, 1206, 31, 8)
    visits = parse_visits(load("visits.json"))
    assert [point.views for point in visits] == [1888, 1512, 1630, 1842]
    assert parse_commerce(
        load("commerce-orders.json"), expected_date=date(2026, 7, 27)
    ) == Commerce(
        orders=14,
        sales=546.0,
        currency="USD",
        series=[
            DayOrders(date=date(2026, 7, 26), orders=9, sales=371.5),
            DayOrders(date=date(2026, 7, 27), orders=14, sales=546.0),
        ],
    )
    unsorted = table(ORDERS, [TODAY, 14, 546, "EUR"], ["2026-07-26", 9, 1.5, "EUR"])
    commerce = parse_commerce(unsorted, expected_date=date(2026, 7, 27))
    assert [row.orders for row in commerce.series] == [9, 14]
    assert (commerce.orders, commerce.sales) == (14, 546)

    # A mapped domain's blog_url is the internal *.wordpress.com address.
    assert site_from_token(
        {"blog_id": "123", "blog_url": "https://northstar.test"},
        configured_site="northstar.test",
    ) == SiteRef(id=123, name="northstar.test", url="https://northstar.test")
    assert site_from_token(
        {"blog_id": "9", "blog_url": "http://internal.wordpress.com"},
        configured_site="pretty.example.com",
    ) == SiteRef(id=9, name="pretty.example.com", url="https://pretty.example.com")
    # `sop login` records a mapped domain it verified; the frame still names
    # the domain, not the internal address.
    assert site_from_token(
        {
            "blog_id": "9",
            "blog_url": "http://internal.wordpress.com",
            "verified_site": "pretty.example.com",
        },
        configured_site="pretty.example.com",
    ) == SiteRef(id=9, name="pretty.example.com", url="https://pretty.example.com")
    # Configured by its ID, the site has no other address than blog_url, also
    # when `sop login` verified the ID because the token named no blog_id.
    assert site_from_token(
        {"blog_id": "9", "blog_url": "https://pretty.example.com"},
        configured_site="9",
    ) == SiteRef(id=9, name="9", url="https://pretty.example.com")
    assert site_from_token(
        {"blog_url": "https://pretty.example.com", "verified_site": "9"},
        configured_site="9",
    ) == SiteRef(id=None, name="9", url="https://pretty.example.com")
    # Hosts that agree keep the token's own URL, whatever the case or padding.
    assert (
        site_from_token(
            {"blog_id": "9", "blog_url": "http://Example.com/"},
            configured_site=" Example.COM ",
        ).url
        == "http://Example.com/"
    )


def test_a_fetch_covers_the_day_wordpress_com_names(store: Config) -> None:
    """WordPress.com names the site's day, and every later request asks for it."""
    # At 22:30 UTC a site at UTC+3 is on the 28th.
    site = FakeSite("2026-07-28")
    snapshot = fetch(site, store, now=datetime(2026, 7, 27, 22, 30, tzinfo=UTC))

    assert site.asked == [
        "summary None",
        "summary 2026-07-27",
        "visits 2026-07-28 30",
        "orders 2026-07-28 30",
    ]
    assert (snapshot.today.views, snapshot.yesterday.views) == (28, 27)
    assert (snapshot.date, snapshot.utc_offset) == (
        date(2026, 7, 28),
        timedelta(hours=3),
    )
    assert snapshot.site_fetched_at == datetime(2026, 7, 28, 1, 30, tzinfo=PLUS_THREE)
    assert snapshot.commerce is not None
    assert snapshot.commerce.orders == 2

    # A fetch that straddles the site's midnight, or a clock a few seconds
    # off, is still dated on the day WordPress.com named.
    for clock, named, dated in (
        (
            datetime(2026, 7, 27, 20, 59, 50, tzinfo=UTC),
            "2026-07-28",
            datetime(2026, 7, 28, tzinfo=PLUS_THREE),
        ),
        (
            datetime(2026, 7, 27, 21, 0, 5, tzinfo=UTC),
            "2026-07-27",
            datetime(2026, 7, 27, 23, 59, 59, tzinfo=PLUS_THREE),
        ),
    ):
        assert fetch(FakeSite(named), store, now=clock).site_fetched_at == dated

    traffic = FakeSite()
    assert fetch(traffic, replace(store, view="stats")).commerce is None
    assert not any(request.startswith("orders") for request in traffic.asked)


def test_an_answer_for_another_day_fails_the_fetch(store: Config) -> None:
    """Each would draw one day's numbers under another day's date."""
    for answers, message in (
        ({"today": {**summary(TODAY), "date": "27/07/2026"}}, "stats/summary date"),
        ({"today": {**summary(TODAY), "utc_offset": None}}, "summary utc_offset"),
        ({"yesterday": summary(TODAY)}, "stats/summary answered 2026-07-27"),
        (
            {"visits": table(VISITS, [TODAY, 1, 1], ["2026-07-28", 1, 1])},
            "stats/visits answered 2026-07-28",
        ),
        (
            {"orders": table(ORDERS, ["2026-07-26", 1, 1.0, "USD"])},
            "stats/orders does not cover 2026-07-27",
        ),
    ):
        with pytest.raises(ApiShapeError, match=message):
            fetch(FakeSite(**answers), store)


def test_parsers_fail_loudly_rather_than_invent_a_number() -> None:
    orders = partial(parse_commerce, expected_date=date(2026, 7, 27))
    for parse, answer, message in (
        (parse_summary, {**summary(TODAY), "visitors": -1}, "visitors must not be"),
        (parse_summary, {**summary(TODAY), "likes": None}, "likes is not a whole"),
        (parse_visits, table(VISITS[:2], [TODAY, 1]), "must include period, views"),
        (parse_visits, table(VISITS, [TODAY, 1, 1], [TODAY, 2, 2]), "more than one"),
        # The cache could hold neither NaN nor a number too large for a float.
        (orders, table(ORDERS, [TODAY, 1, float("nan"), "EUR"]), "is not a number"),
        (orders, table(ORDERS, [TODAY, 1, 10**310, "EUR"]), "is not a number"),
        (
            orders,
            table(ORDERS, ["2026-07-26", 9, 1, "EUR"], [TODAY, 14, 546, "USD"]),
            "more than one currency",
        ),
        (orders, table(ORDERS, [TODAY, 14, 546, "$"]), r"currency '\$' is not"),
    ):
        with pytest.raises(ApiShapeError, match=message):
            parse(answer)


def test_a_store_fetch_that_cannot_read_its_orders_fails(store: Config) -> None:
    """A fresh snapshot never lacks its orders; a refusal says what to change."""
    with pytest.raises(TransientClientError):
        fetch(
            FakeSite(orders=TransientClientError("WordPress.com returned 502")), store
        )

    def refusal(error: Exception) -> str:
        with pytest.raises(ConfigError, match="SOP_VIEW=stats") as raised:
            fetch(FakeSite(orders=error), store)
        return str(raised.value)

    refused = AuthenticationError("WordPress.com rejected the token (403).")
    assert "refused it for orders" in refusal(refused)
    unsynced = refusal(NoStoreData(503, "woocommerce_stats_error"))
    assert "has no WooCommerce data for this site" in unsynced
    assert "sop login" not in unsynced, "WooCommerce's own permission check passed"
    unmanaged = refusal(NoStoreData(400, "woocommerce_unauthorized_access"))
    assert "400 (woocommerce_unauthorized_access)" in unmanaged
    assert "may not read the store's data" in unmanaged
