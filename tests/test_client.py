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


def response(status: int, payload: object) -> Mock:
    item = Mock(spec=requests.Response)
    item.status_code = status
    item.json.return_value = payload
    return item


def client_answering(*answers: object) -> tuple[StatsClient, Mock]:
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.get.side_effect = list(answers)
    return StatsClient(token="secret", site="example.com", session=session), session


def test_each_request_names_its_endpoint_and_day() -> None:
    ok = response(200, {})
    client, session = client_answering(*[ok] * 4)

    client.summary()
    client.summary(date="2026-07-26")
    client.visits(date="2026-07-27", quantity=30)
    client.commerce_orders(date="2026-07-27", quantity=30)

    assert session.headers["Authorization"] == "Bearer secret"
    summary = f"{API_BASE_URL}/sites/example.com/stats/summary"
    window = {"unit": "day", "quantity": 30, "date": "2026-07-27"}
    assert session.get.call_args_list == [
        call(summary, params={"period": "day", "num": 1}, timeout=20),
        call(
            summary,
            params={"period": "day", "num": 1, "date": "2026-07-26"},
            timeout=20,
        ),
        call(
            f"{API_V1_BASE_URL}/sites/example.com/stats/visits",
            params={**window, "stat_fields": "views,visitors"},
            timeout=20,
        ),
        call(
            f"{WPCOM_V2_BASE_URL}/sites/example.com/stats/orders",
            params={**window, "stat_fields": "orders,total_sales,currency"},
            timeout=20,
        ),
    ]


def test_only_an_outage_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rejected login, or WooCommerce's no-store answer, even as a 503, is not.
    WordPress.com answers a revoked token with a 400."""
    monkeypatch.setattr("sop.client.time.sleep", Mock())

    for status, error in ((401, "unauthorized"), (400, "invalid_token")):
        client, session = client_answering(response(status, {"error": error}))
        with pytest.raises(AuthenticationError, match="Run `sop login` again"):
            client.summary()
        assert session.get.call_count == 1

    for status, code in (
        (400, "woocommerce_unauthorized_access"),
        (503, "woocommerce_stats_error"),
    ):
        client, session = client_answering(response(status, {"code": code}))
        with pytest.raises(NoStoreData, match=rf"{status} \({code}\)") as raised:
            client.commerce_orders(date="2026-07-27", quantity=30)
        assert raised.value.code == code
        assert session.get.call_count == 1

    client, session = client_answering(*[response(503, {"error": "down"})] * 3)
    with pytest.raises(TransientClientError):
        client.summary()
    assert session.get.call_count == 3

    client, session = client_answering(
        requests.Timeout("read"), response(200, {"views": 1})
    )
    assert client.summary() == {"views": 1}


def test_a_refusal_names_its_error_code_but_never_echoes_the_body() -> None:
    """Free text a server or proxy wrote may echo the request, so cron never logs it."""
    page = response(404, None)
    page.json.side_effect = ValueError("not JSON")
    for answer, named in (
        (response(404, {"error": "unknown_blog", "message": "?k=s3"}), "unknown_blog"),
        (response(404, {"code": "rest_no_route", "message": "?k=s3"}), "rest_no_route"),
        (page, "404."),
    ):
        client, _ = client_answering(answer)
        with pytest.raises(ResponseError) as caught:
            client.summary()
        assert named in str(caught.value)
        assert "s3" not in str(caught.value)

    proxy = response(200, None)
    proxy.json.side_effect = requests.JSONDecodeError("Expecting value", "<html>", 0)
    client, _ = client_answering(proxy)
    with pytest.raises(ResponseError, match="invalid JSON"):
        client.summary()
