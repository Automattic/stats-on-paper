"""Thin WordPress.com Stats API client."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote

import requests

API_BASE_URL = "https://public-api.wordpress.com/rest/v1.1"
# The visits endpoint must stay on v1: v1.1 rejects a token that carries only
# the `stats` scope.
API_V1_BASE_URL = "https://public-api.wordpress.com/rest/v1"
WPCOM_V2_BASE_URL = "https://public-api.wordpress.com/wpcom/v2"
ATTEMPTS = 3


class ClientError(RuntimeError):
    """A WordPress.com request failed."""


class AuthenticationError(ClientError):
    """The access token is invalid or lacks permission."""


class TransientClientError(ClientError):
    """A timeout, connection problem, or server error may succeed later."""


class ResponseError(ClientError):
    """A non-retryable API response was returned."""


class NoStoreData(ResponseError):
    """WordPress.com has no WooCommerce data for this site that this login may
    read; `code` says which."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"WordPress.com returned {status} ({code}).")
        self.code = code


# WooCommerce's stats answer with these, read in their server source: 400 when
# the login is not an administrator or shop manager that the site's Jetpack
# connection knows, 503 when the site is not a Jetpack site or has no synced
# store data. Asking again gets the same answer.
NO_STORE_CODES = frozenset(
    {"woocommerce_unauthorized_access", "woocommerce_stats_error"}
)


class StatsClient:
    """One method per WordPress.com endpoint."""

    def __init__(
        self,
        *,
        token: str,
        site: str,
        session: requests.Session | None = None,
        timeout: float = 20,
    ) -> None:
        self.site = quote(site, safe="")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.session.headers.update({"Authorization": f"Bearer {token}"})

    def summary(self, *, date: str | None = None) -> dict[str, Any]:
        """One day's totals; with no `date`, the site's own today."""

        params: dict[str, str | int] = {"period": "day", "num": 1}
        if date is not None:
            params["date"] = date
        return self._get(
            f"{API_BASE_URL}/sites/{self.site}/stats/summary", params=params
        )

    def visits(self, *, date: str, quantity: int) -> dict[str, Any]:
        """Daily views and visitors for `quantity` days up to `date`.

        WordPress.com's code includes `date` as the last row, whatever its docs
        say of "visits earlier than" it.
        """

        return self._get(
            f"{API_V1_BASE_URL}/sites/{self.site}/stats/visits",
            params={
                "unit": "day",
                "quantity": quantity,
                "date": date,
                "stat_fields": "views,visitors",
            },
        )

    def commerce_orders(self, *, date: str, quantity: int) -> dict[str, Any]:
        return self._get(
            f"{WPCOM_V2_BASE_URL}/sites/{self.site}/stats/orders",
            params={
                "unit": "day",
                "quantity": quantity,
                "date": date,
                "stat_fields": "orders,total_sales,currency",
            },
        )

    def _get(self, url: str, *, params: dict[str, str | int]) -> dict[str, Any]:
        failure = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(0.5 * 2 ** (attempt - 1))
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as error:
                failure = (
                    f"WordPress.com request failed after {ATTEMPTS} attempts: {error}"
                )
                continue
            except requests.RequestException as error:
                raise ResponseError(
                    f"WordPress.com request could not be sent: {error}"
                ) from error

            status = response.status_code
            code = error_code(response) if status >= 400 else None
            # A revoked token is answered with a 400, not a 401.
            if status in {401, 403} or code == "invalid_token":
                raise AuthenticationError(
                    f"WordPress.com rejected the token ({status}). Run `sop login` "
                    "again."
                )
            if code is not None and code in NO_STORE_CODES:
                raise NoStoreData(status, code)
            if status >= 500:
                failure = f"WordPress.com returned {status}"
                continue
            if status >= 400:
                # The body may be a proxy's page or echo the request, and this
                # message reaches cron logs, so only the error code travels.
                raise ResponseError(
                    f"WordPress.com returned {status}"
                    + (f" ({code})." if code else ".")
                )

            try:
                payload = response.json()
            except requests.JSONDecodeError as error:
                raise ResponseError("WordPress.com returned invalid JSON.") from error
            if not isinstance(payload, dict):
                raise ResponseError(
                    "WordPress.com returned JSON that is not an object."
                )
            return payload
        raise TransientClientError(failure)


_ERROR_CODE = re.compile(r"[a-z0-9_]{1,64}")


def error_code(response: requests.Response) -> str | None:
    """The short code of a JSON error body, such as `unknown_blog`: under
    `error` in WordPress.com's v1 APIs, under `code` in wpcom/v2."""

    try:
        body = response.json()
    except ValueError:
        return None
    code = body.get("error", body.get("code")) if isinstance(body, dict) else None
    return short_code(code)


def short_code(value: object) -> str | None:
    """`value` if it is a short machine code, else None, so an error's free
    text is never passed on."""

    if isinstance(value, str) and _ERROR_CODE.fullmatch(value):
        return value
    return None
