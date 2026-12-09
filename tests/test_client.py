from __future__ import annotations

from unittest.mock import Mock, call

import pytest
import requests

from sop.client import (
    API_BASE_URL,
    API_V1_BASE_URL,
    WPCOM_V2_BASE_URL,
    AuthenticationError,
    NoStoreData,
    ResponseError,
    StatsClient,
    TransientClientError,
)


def response(status: int, payload: dict[str, object]) -> Mock:
    item = Mock(spec=requests.Response)
    item.status_code = status
    item.json.return_value = payload
    item.text = str(payload)
    return item


def test_client_uses_bearer_and_endpoint_params() -> None:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = response(
        200,
        {
            "fields": ["period", "views", "visitors"],
            "data": [],
        },
    )
    client = StatsClient(token="secret", site="example.com", session=session)

    client.visits(date="2026-07-27", quantity=30)

    assert session.headers["Authorization"] == "Bearer secret"
    session.get.assert_called_once_with(
        f"{API_V1_BASE_URL}/sites/example.com/stats/visits",
        params={
            "unit": "day",
            "quantity": 30,
            "date": "2026-07-27",
            "stat_fields": "views,visitors",
        },
        timeout=20,
    )


def test_the_orders_request_asks_for_sales_and_their_currency() -> None:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = response(200, {"fields": ["period"], "data": []})
    client = StatsClient(token="secret", site="example.com", session=session)

    client.commerce_orders(date="2026-07-27", quantity=30)

    session.get.assert_called_once_with(
        f"{WPCOM_V2_BASE_URL}/sites/example.com/stats/orders",
        params={
            "unit": "day",
            "quantity": 30,
            "date": "2026-07-27",
            "stat_fields": "orders,total_sales,currency",
        },
        timeout=20,
    )


def test_a_summary_without_a_day_is_asked_for_the_sites_today() -> None:
    """With no `date`, WordPress.com answers for the site's own today."""
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = response(200, {"date": "2026-07-27"})
    client = StatsClient(token="secret", site="example.com", session=session)

    client.summary()
    client.summary(date="2026-07-26")

    summary = f"{API_BASE_URL}/sites/example.com/stats/summary"
    assert session.get.call_args_list == [
        call(summary, params={"period": "day", "num": 1}, timeout=20),
        call(
            summary,
            params={"period": "day", "num": 1, "date": "2026-07-26"},
            timeout=20,
        ),
    ]


def test_client_does_not_retry_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = response(401, {"error": "unauthorized"})
    sleep = Mock()
    monkeypatch.setattr("sop.client.time.sleep", sleep)
    client = StatsClient(token="bad", site="example.com", session=session)

    with pytest.raises(AuthenticationError, match="Run `sop login` again"):
        client.summary(date="2026-07-27")

    assert session.get.call_count == 1
    sleep.assert_not_called()


def test_client_retries_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.side_effect = [
        response(503, {"error": "down"}),
        response(503, {"error": "down"}),
        response(503, {"error": "down"}),
    ]
    monkeypatch.setattr("sop.client.time.sleep", Mock())
    client = StatsClient(token="token", site="example.com", session=session)

    with pytest.raises(TransientClientError):
        client.visits(date="2026-07-27", quantity=30)

    assert session.get.call_count == 3


@pytest.mark.parametrize(
    ("payload", "named"),
    [
        (
            {"error": "unknown_blog", "message": "No blog at https://x.test/?k=s3"},
            "unknown_blog",
        ),
        # The wpcom/v2 endpoints name it `code`, as WordPress's REST API does.
        (
            {"code": "rest_no_route", "message": "No route at /x?k=s3", "data": {}},
            "rest_no_route",
        ),
        (None, None),
    ],
)
def test_a_refused_request_names_its_error_code_but_never_echoes_the_body(
    payload: dict[str, object] | None, named: str | None
) -> None:
    """The message reaches stderr and cron logs, so only WordPress.com's own
    error code travels with it, never free text a server or proxy wrote."""
    session = Mock(spec=requests.Session)
    session.headers = {}
    refused = response(404, payload or {})
    if payload is None:
        refused.json.side_effect = ValueError("not JSON")
        refused.text = "<html>proxy 10.0.0.7 says no</html>"
    session.get.return_value = refused
    client = StatsClient(token="token", site="example.com", session=session)

    with pytest.raises(ResponseError) as caught:
        client.summary(date="2026-07-27")

    message = str(caught.value)
    assert "404" in message
    if named:
        assert named in message
    assert "s3" not in message and "10.0.0.7" not in message


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "woocommerce_unauthorized_access"), (503, "woocommerce_stats_error")],
)
def test_a_site_without_store_data_is_refused_at_once(
    status: int, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WooCommerce's stats answer a site that has no store data, or none this
    login may read, with codes of their own. A 503 that names one is that
    answer, not an outage, so it is not asked again."""
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.return_value = response(
        status, {"code": code, "message": "Not Synced Data", "data": {"status": status}}
    )
    monkeypatch.setattr("sop.client.time.sleep", Mock())
    client = StatsClient(token="token", site="example.com", session=session)

    with pytest.raises(NoStoreData, match=rf"{status} \({code}\)") as raised:
        client.commerce_orders(date="2026-07-27", quantity=30)

    assert raised.value.code == code

    assert session.get.call_count == 1


def test_client_retries_a_timeout_before_giving_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.side_effect = [
        requests.Timeout("read timed out"),
        response(200, {"views": 1}),
    ]
    monkeypatch.setattr("sop.client.time.sleep", Mock())
    client = StatsClient(token="token", site="example.com", session=session)

    assert client.summary(date="2026-07-27") == {"views": 1}
    assert session.get.call_count == 2


def test_a_200_that_is_not_json_is_a_response_error() -> None:
    """A proxy's page answered with 200 is not stats; the service then shows
    the last good snapshot with its own age."""
    session = Mock(spec=requests.Session)
    session.headers = {}
    page = response(200, {})
    page.json.side_effect = requests.JSONDecodeError("Expecting value", "<html>", 0)
    session.get.return_value = page
    client = StatsClient(token="token", site="example.com", session=session)

    with pytest.raises(ResponseError, match="invalid JSON"):
        client.summary(date="2026-07-27")
