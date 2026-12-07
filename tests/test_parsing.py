from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from sop.client import AuthenticationError, ResponseError, TransientClientError
from sop.config import Config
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
        series=[
            DayOrders(date=date(2026, 7, 26), orders=9),
            DayOrders(date=date(2026, 7, 27), orders=14),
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
        timezone="Europe/Madrid",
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
        def summary(self, *, date: str) -> dict[str, Any]:
            filename = (
                "summary-today.json"
                if date == "2026-07-27"
                else "summary-yesterday.json"
            )
            return load_fixture(fixture_dir, filename)

        def visits(self, *, quantity: int) -> dict[str, Any]:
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
    unsorted = {
        "fields": ["period", "orders"],
        "data": [["2026-07-27", 14], ["2026-07-26", 9]],
    }
    commerce = parse_commerce(unsorted, expected_date=date(2026, 7, 27))
    assert commerce.orders == 14
    assert [row.orders for row in commerce.series] == [9, 14]

    missing_today = {"fields": ["period", "orders"], "data": [["2026-07-26", 9]]}
    with pytest.raises(ApiShapeError, match="does not cover 2026-07-27"):
        parse_commerce(missing_today, expected_date=date(2026, 7, 27))

    repeated = {
        "fields": ["period", "orders"],
        "data": [["2026-07-26", 2], ["2026-07-26", 8], ["2026-07-27", 7]],
    }
    with pytest.raises(ApiShapeError, match="more than one 2026-07-26"):
        parse_commerce(repeated, expected_date=date(2026, 7, 27))


def test_a_fetch_without_the_orders_it_was_asked_for_fails(
    fixture_dir: Path, tmp_path: Path
) -> None:
    """SOP_COMMERCE=true asks for orders, so a fetch that cannot read them
    fails as a whole, and the last snapshot, orders included, is shown with
    its own age. A login refused for orders alone is not a dead login: the
    stats calls just worked with it, so the error names SOP_COMMERCE rather
    than `sop login`, and the cache may still answer."""

    class OrdersFail:
        def __init__(self, error: Exception) -> None:
            self.error = error

        def summary(self, *, date: str) -> dict[str, Any]:
            return load_fixture(fixture_dir, "summary-today.json")

        def visits(self, *, quantity: int) -> dict[str, Any]:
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
    with pytest.raises(ResponseError, match="SOP_COMMERCE=false") as raised:
        snapshot_from_client(
            OrdersFail(refused),  # type: ignore[arg-type]
            config=_config(tmp_path),
            site=site,
            now=now,
        )
    assert "sop login" not in str(raised.value), (
        "the login works; it cannot read orders"
    )


def test_the_sites_own_utc_offset_decides_which_day_is_today(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """WordPress.com counts a site's stats by the site's UTC offset and states
    it in every summary. With SOP_TZ left at UTC for a site at UTC+3, 22:30
    UTC is already 01:30 on the 28th there: the panel shows the 28th rather
    than all of the 27th under TODAY, and the log names the setting to fix."""
    asked: list[str] = []
    views = {"2026-07-28": 12, "2026-07-27": 1842}

    class SiteAtPlusThree:
        def summary(self, *, date: str) -> dict[str, Any]:
            asked.append(date)
            return {
                "date": date,
                "period": "day",
                "utc_offset": 3,
                "views": views[date],
                "visitors": 5,
                "likes": 0,
                "comments": 0,
            }

        def visits(self, *, quantity: int) -> dict[str, Any]:
            return {
                "fields": ["period", "views", "visitors"],
                "data": [["2026-07-27", 1842, 1206], ["2026-07-28", 12, 5]],
            }

        def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
            asked.append(f"orders {date}")
            return {"fields": ["period", "orders"], "data": [[date, 1]]}

    site = SiteRef(id=1, name="example.com", url="https://example.com")
    now = datetime(2026, 7, 27, 22, 30, tzinfo=UTC)

    with caplog.at_level(logging.WARNING):
        snapshot = snapshot_from_client(
            SiteAtPlusThree(),  # type: ignore[arg-type]
            config=replace(_config(tmp_path), timezone="UTC"),
            site=site,
            now=now,
        )
    assert (snapshot.today.views, snapshot.yesterday.views) == (12, 1842)
    assert "orders 2026-07-28" in asked
    assert "SOP_TZ" in caplog.text
    assert "UTC+3" in caplog.text

    asked.clear()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        snapshot_from_client(
            SiteAtPlusThree(),  # type: ignore[arg-type]
            config=replace(_config(tmp_path), timezone="Europe/Istanbul"),
            site=site,
            now=now,
        )
    assert asked == ["2026-07-28", "2026-07-27", "orders 2026-07-28"]
    assert caplog.text == "", "a matching SOP_TZ costs no request and no warning"
