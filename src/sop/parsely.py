"""Thin Parse.ly API client."""

from __future__ import annotations

import time
from datetime import date
from typing import Any

import requests

from sop.client import ATTEMPTS, ResponseError, TransientClientError
from sop.config import ConfigError

API_BASE_URL = "https://api.parsely.com/v2"


class ParselyClient:
    """One method per Parse.ly endpoint.

    The API secret travels in each request's address, which `requests` puts in
    its errors, so no message or chained exception repeats one. A redirect is
    never followed: it could repeat the secret over plain http or to another
    host.
    """

    def __init__(
        self,
        *,
        site_id: str,
        secret: str,
        session: requests.Session | None = None,
        timeout: float = 20,
    ) -> None:
        self.credentials = {"apikey": site_id, "secret": secret}
        self.session = session or requests.Session()
        self.timeout = timeout

    def channels(self, day: date) -> list[Any]:
        """Each channel's views for one day: the only totals for a whole site."""

        return self._get("analytics/channels", day, day, limit="100")

    def sections(self, day: date) -> list[Any]:
        """Each section's engaged minutes for one day. `sort` also decides the
        metric an answer carries, and 2,000 is the largest `limit`."""

        return self._get(
            "analytics/sections", day, day, sort="engaged_minutes", limit="2000"
        )

    def posts(self, first: date, last: date, *, limit: int) -> list[Any]:
        """The most viewed posts from `first` to `last`, the most viewed first."""

        return self._get("analytics/posts", first, last, sort="views", limit=str(limit))

    def _get(self, path: str, first: date, last: date, **params: str) -> list[Any]:
        # Parse.ly reads a bare date in the time zone it has for the site, and
        # as an end it means 23:59, so these are the days its dashboard shows.
        period = {"period_start": first.isoformat(), "period_end": last.isoformat()}
        failure = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(0.5 * 2 ** (attempt - 1))
            try:
                response = self.session.get(
                    f"{API_BASE_URL}/{path}",
                    params={**self.credentials, **period, **params},
                    timeout=self.timeout,
                    allow_redirects=False,
                )
            except (requests.Timeout, requests.ConnectionError) as error:
                failure = (
                    f"Parse.ly request failed after {ATTEMPTS} attempts "
                    f"({type(error).__name__})."
                )
                continue
            except requests.RequestException as error:
                raise ResponseError(
                    f"Parse.ly request could not be sent ({type(error).__name__})."
                ) from None

            status, data = _read(response)
            if status in {401, 403}:
                raise ConfigError(
                    f"Parse.ly refused PARSELY_SITE_ID and PARSELY_API_SECRET "
                    f"({status}). Copy both again from API settings in your "
                    "Parse.ly dashboard, which shows an API secret only if your "
                    "plan includes the Parse.ly API."
                )
            if status >= 500:
                failure = f"Parse.ly returned {status}."
                continue
            if status >= 400:
                raise ResponseError(f"Parse.ly returned {status}.")
            if status >= 300:
                raise ResponseError(f"Parse.ly answered with a redirect ({status}).")
            if not isinstance(data, list):
                raise ResponseError("Parse.ly returned JSON without a data list.")
            return data
        raise TransientClientError(failure) from None


def _read(response: requests.Response) -> tuple[int, Any]:
    """An answer's status and its data. Parse.ly answers most failures with a
    200 whose body holds the real status in `code`."""

    status = response.status_code
    if status >= 300:
        return status, None
    try:
        body = response.json()
    except requests.JSONDecodeError:
        raise ResponseError("Parse.ly returned invalid JSON.") from None
    if not isinstance(body, dict):
        return status, None
    if body.get("success") is not True:
        code = body.get("code")
        return code if isinstance(code, int) else status, None
    return status, body.get("data")
