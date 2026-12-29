"""Parse.ly as the stats source: its requests, its refusals, its snapshot."""

from __future__ import annotations

import sys
import traceback
from collections.abc import Collection
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
import responses
from PIL import Image
from responses import matchers

import sop.cli
from sop.cache import SnapshotCache
from sop.cli import run
from sop.client import ResponseError, TransientClientError
from sop.config import Config, ConfigError, load_config
from sop.http_service import create_app
from sop.models import DayPoint, SiteRef, StatsSnapshot, TopPost, Totals
from sop.parsely import API_BASE_URL, ParselyClient
from sop.render import render
from sop.render.palette import PROFILES
from sop.schedule import ScheduleState
from sop.service import (
    ApiShapeError,
    build_service,
    cache_key,
    finished_days,
    parse_channel_views,
    parse_engaged_minutes,
    parse_top_posts,
    snapshot_from_parsely,
)
from sop.trmnl import failure_note

CHANNELS = f"{API_BASE_URL}/analytics/channels"
SECTIONS = f"{API_BASE_URL}/analytics/sections"
POSTS = f"{API_BASE_URL}/analytics/posts"
SECRET = "s3cret-value"
WEBHOOK = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
NOON = datetime(2026, 7, 27, 12, tzinfo=UTC)
TODAY = date(2026, 7, 27)


def website(views: int) -> dict[str, Any]:
    """The one row most sites have. It holds views alone, whatever the sort."""
    return {"channel": "website", "metrics": {"views": views}}


def section(minutes: float) -> dict[str, Any]:
    return {"section": "Harbour", "metrics": {"engaged_minutes": minutes}}


def post(title: Any, views: int = 1) -> dict[str, Any]:
    url = "https://northstar.test/"
    return {"title": title, "url": url, "metrics": {"views": views}}


def answer(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"success": True, "data": list(rows), "links": {}, "meta": {}}


def refusal(code: int) -> dict[str, Any]:
    # A 422 names the parameters it was sent.
    return {"success": False, "code": code, "message": f"Bad: {SECRET}"}


class FakeParsely:
    """Parse.ly for one site, whose views are the day of the month and whose
    engaged minutes are twice that, over two sections; it has nothing for the
    days in `empty`."""

    def __init__(self, empty: Collection[date] = ()) -> None:
        self.asked: list[date] = []
        self.asked_sections: list[date] = []
        self.asked_posts: list[tuple[date, date, int]] = []
        self.empty = empty

    def channels(self, day: date) -> list[Any]:
        self.asked.append(day)
        return [] if day in self.empty else [website(day.day)]

    def sections(self, day: date) -> list[Any]:
        self.asked_sections.append(day)
        return [] if day in self.empty else [section(day.day), section(day.day)]

    def posts(self, first: date, last: date, *, limit: int) -> list[Any]:
        self.asked_posts.append((first, last, limit))
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        if all(day in self.empty for day in days):
            return []
        return [post("Harbour tunnel opens", 100 + first.day), post("Tides", 1)]


@pytest.fixture
def parsely(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Config:
    monkeypatch.setenv("SOP_SOURCE", "parsely")
    monkeypatch.setenv("PARSELY_SITE_ID", "northstar.test")
    monkeypatch.setenv("PARSELY_API_SECRET", SECRET)
    monkeypatch.setenv("PARSELY_TIME_ZONE", "UTC")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("SOP_SERIES_DAYS", "5")
    for name in (
        "WPCOM_SITE",
        "SOP_VIEW",
        "SOP_PERIOD",
        "SOP_PANEL",
        "SOP_TRMNL_WEBHOOK_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    return load_config()


@pytest.fixture
def client() -> ParselyClient:
    return ParselyClient(site_id="northstar.test", secret=SECRET)


@responses.activate
def test_a_request_names_one_day_as_the_site_counts_it(client: ParselyClient) -> None:
    """A bare date is the whole day in the time zone Parse.ly has for the
    site, so a wrong PARSELY_TIME_ZONE never moves a day's hours."""
    responses.get(CHANNELS, json=answer(website(3)))

    assert client.channels(TODAY) == [website(3)]

    request = responses.calls[0].request
    url = request.url
    assert url is not None and request.req_kwargs["timeout"] == 20
    assert parse_qs(urlsplit(url).query) == {
        "apikey": ["northstar.test"],
        "secret": [SECRET],
        "period_start": ["2026-07-27"],
        "period_end": ["2026-07-27"],
        "limit": ["100"],
    }

    # `sort` also decides which metric an answer carries.
    responses.get(SECTIONS, json=answer(section(2.5)))
    responses.get(POSTS, json=answer(post("Tides")))
    assert client.sections(TODAY) == [section(2.5)]
    week_ago = date(2026, 7, 21)
    assert client.posts(week_ago, TODAY, limit=5) == [post("Tides")]
    for call, sort, limit, start in (
        (responses.calls[1], "engaged_minutes", "2000", "2026-07-27"),
        (responses.calls[2], "views", "5", "2026-07-21"),
    ):
        assert call.request.url is not None
        query = parse_qs(urlsplit(call.request.url).query)
        assert (query["sort"], query["limit"]) == ([sort], [limit])
        assert query["period_start"] == [start]
        assert query["period_end"] == ["2026-07-27"]


@responses.activate
def test_a_failure_inside_a_200_is_still_a_failure(
    client: ParselyClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parse.ly answers 200 and puts the real status in the body. Only an
    outage is asked again, and a refusal is a setting to fix."""
    monkeypatch.setattr("sop.parsely.time.sleep", Mock())
    cases: tuple[tuple[int, Any, type[Exception], int], ...] = (
        (200, refusal(403), ConfigError, 1),
        (200, refusal(401), ConfigError, 1),
        (403, refusal(403), ConfigError, 1),
        (200, refusal(422), ResponseError, 1),
        (200, refusal(500), TransientClientError, 3),
        (503, {}, TransientClientError, 3),
        (200, {"success": False}, ResponseError, 1),
        (200, {"success": False, "data": []}, ResponseError, 1),
        (200, {"success": True}, ResponseError, 1),
        (200, {"data": []}, ResponseError, 1),
        (200, ["not", "an", "object"], ResponseError, 1),
    )
    for status, body, error, requests_sent in cases:
        responses.reset()
        responses.get(CHANNELS, status=status, json=body)
        with pytest.raises(error) as caught:
            client.channels(TODAY)
        assert len(responses.calls) == requests_sent, (status, body)
        assert SECRET not in str(caught.value)

    responses.reset()
    responses.get(CHANNELS, body="<html>")
    with pytest.raises(ResponseError, match="invalid JSON"):
        client.channels(TODAY)


@responses.activate
def test_the_secret_never_follows_a_redirect(client: ParselyClient) -> None:
    """The secret is in the address, which a redirect could repeat over plain
    http or to another host."""
    elsewhere = f"http://elsewhere.test/?secret={SECRET}"
    responses.get(CHANNELS, status=301, headers={"Location": elsewhere})

    with pytest.raises(ResponseError, match="redirect") as caught:
        client.channels(TODAY)
    assert len(responses.calls) == 1
    assert SECRET not in str(caught.value) and "elsewhere" not in str(caught.value)


def test_a_failed_connection_never_shows_the_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The secret travels in the address, which `requests` puts in its errors.
    Only an outage is asked again."""
    sleep = Mock()
    monkeypatch.setattr("sop.parsely.time.sleep", sleep)
    leaky = f"Max retries exceeded with url: /v2/analytics?secret={SECRET}"
    for error, kind, requests_sent in (
        (requests.ConnectionError(leaky), TransientClientError, 3),
        (requests.ReadTimeout(leaky), TransientClientError, 3),
        (requests.exceptions.InvalidURL(leaky), ResponseError, 1),
    ):
        session = Mock(spec=requests.Session)
        session.get.side_effect = error
        client = ParselyClient(site_id="a.test", secret=SECRET, session=session)
        with pytest.raises(kind) as caught:
            client.channels(TODAY)
        assert session.get.call_count == requests_sent
        # `sop serve` logs a traceback, which would show a chained error too.
        assert SECRET not in "".join(traceback.format_exception(caught.value))
    assert [call.args for call in sleep.call_args_list] == [(0.5,), (1,)] * 2


def test_a_days_figures_add_up_its_rows() -> None:
    """Apple News stays out, as in Parse.ly's own totals. A day without
    traffic has no rows."""
    amp = {"channel": "amp", "metrics": {"views": 10}}
    apple = [{"channel": n, "metrics": {"views": 99}} for n in ("apln", "apln-rta")]

    assert parse_channel_views([website(75), amp, *apple]) == 85
    assert parse_channel_views([]) == 0
    assert parse_engaged_minutes([section(0.8), section(2.5)]) == 3.3
    # Tenths of a minute, which a float adds up to 1.0999999999999999.
    assert parse_engaged_minutes([section(0.1)] * 11) == 1.1
    assert parse_engaged_minutes([]) == 0


def test_a_top_post_is_its_title_and_its_views() -> None:
    """A title is one line on the screen, whatever its spacing in the page."""
    rows = [post("A Poem\xa0is\n a  Bott ", 4), post("Tides", 3), post(None), post(" ")]

    assert parse_top_posts(rows) == [
        TopPost("A Poem is a Bott", 4),
        TopPost("Tides", 3),
        TopPost("(no title)", 1),
        TopPost("(no title)", 1),
    ]
    assert parse_top_posts([]) == []


def test_a_row_is_never_read_as_zero() -> None:
    for parse, row, message in (
        (parse_channel_views, "website", "channel"),
        (parse_channel_views, {"metrics": {"views": 1}}, "channel"),
        (parse_channel_views, {"channel": "website"}, "metrics"),
        (parse_channel_views, {"channel": "website", "metrics": {}}, "channels views"),
        (parse_channel_views, website(-1), "channels views must not be negative"),
        (parse_engaged_minutes, "section", "metrics"),
        (parse_engaged_minutes, {"metrics": {"views": 1}}, "engaged_minutes"),
        (parse_engaged_minutes, section(float("nan")), "is not a number"),
        (parse_top_posts, {"title": "A"}, "metrics"),
        (parse_top_posts, {"title": "A", "metrics": {}}, "views"),
    ):
        with pytest.raises(ApiShapeError, match=message):
            parse([row])


def test_the_configured_time_zone_decides_which_day_is_today(parsely: Config) -> None:
    """Parse.ly names neither the site's day nor its time zone."""
    fake = FakeParsely()
    late = datetime(2026, 7, 27, 22, 30, tzinfo=UTC)
    config = replace(parsely, parsely_time_zone="Europe/Istanbul", series_days=3)

    snapshot = snapshot_from_parsely(fake, config=config, finished={}, now=late)

    assert (snapshot.date, snapshot.utc_offset) == (
        date(2026, 7, 28),
        timedelta(hours=3),
    )
    assert [day.day for day in fake.asked] == [28, 27, 26], "today's first"
    assert fake.asked_sections == fake.asked
    assert fake.asked_posts == [
        (date(2026, 7, 28), date(2026, 7, 28), 5),
        (date(2026, 7, 22), date(2026, 7, 28), 5),
        (date(2026, 6, 29), date(2026, 7, 28), 5),
    ]
    # No answer counts a whole site's visitors, so none are made up.
    assert snapshot.today == Totals(28, None, None, None, engaged_minutes=56)
    assert snapshot.yesterday == Totals(27, None, None, None, engaged_minutes=54)
    assert snapshot.posts == {
        "today": [TopPost("Harbour tunnel opens", 128), TopPost("Tides", 1)],
        "7-days": [TopPost("Harbour tunnel opens", 122), TopPost("Tides", 1)],
        "30-days": [TopPost("Harbour tunnel opens", 129), TopPost("Tides", 1)],
    }
    assert snapshot.series[0] == DayPoint(date(2026, 7, 26), 26, None, 52)
    assert [(point.date.day, point.views) for point in snapshot.series] == [
        (26, 26),
        (27, 27),
        (28, 28),
    ]
    assert snapshot.fetched_at == late
    assert snapshot.source == "parsely" and snapshot.commerce is None
    assert snapshot.site == SiteRef(None, "northstar.test", "https://northstar.test")

    one_day = replace(config, series_days=1)
    only_today = snapshot_from_parsely(fake, config=one_day, finished={}, now=late)
    assert [point.date.day for point in only_today.series] == [28]
    assert only_today.yesterday.views == 27


def test_only_recent_days_are_asked_for_again(parsely: Config, tmp_path: Path) -> None:
    """Parse.ly answers one day at a time, so a day the last fetch saw at
    least a day after it ended keeps its counts, unless it was empty."""
    cache = SnapshotCache(tmp_path, key="any")
    assert finished_days(cache) == {}

    fake = FakeParsely(empty={date(2026, 7, 24)})
    first = snapshot_from_parsely(fake, config=parsely, finished={}, now=NOON)
    assert len(fake.asked) == 5
    cache.save(first)
    assert sorted(day.day for day in finished_days(cache)) == [23, 25]

    recounted = DayPoint(date(2026, 7, 25), 7, None, engaged_minutes=3)
    fake = FakeParsely()
    second = snapshot_from_parsely(
        fake,
        config=parsely,
        finished={**finished_days(cache), recounted.date: recounted},
        now=NOON + timedelta(days=1),
    )
    assert [day.day for day in fake.asked] == [28, 27, 24, 26]
    assert [point.views for point in second.series] == [24, 7, 26, 27, 28]

    cache.path.write_text("{")
    assert finished_days(cache) == {}


def test_a_site_without_any_traffic_is_a_mistake_not_a_row_of_zeros(
    parsely: Config,
) -> None:
    """Parse.ly answers a request it finds nothing for with an empty list. The
    top posts of 30 days tell a quiet chart from a site it does not know."""
    days = {date(2026, 7, day) for day in range(23, 28)}
    month = {NOON.date() - timedelta(days=ago) for ago in range(30)}
    # Days kept from the last fetch prove nothing about this one's answers.
    seen = {day: DayPoint(day, 9, None, engaged_minutes=3) for day in sorted(days)[:3]}
    for finished in ({}, seen):
        with pytest.raises(ApiShapeError, match="PARSELY_SITE_ID") as caught:
            snapshot_from_parsely(
                FakeParsely(empty=month), config=parsely, finished=finished, now=NOON
            )
        # Swapped with the secret, it would be the secret.
        assert "northstar.test" not in str(caught.value)

        for empty, views in (
            (month - {date(2026, 7, 23)}, [23, 0, 0, 0, 0]),
            (days, [0, 0, 0, 0, 0]),
        ):
            snapshot = snapshot_from_parsely(
                FakeParsely(empty=empty), config=parsely, finished=finished, now=NOON
            )
            assert [point.views for point in snapshot.series] == views, "quiet days"
            assert snapshot.posts is not None and snapshot.posts["today"] == []


def test_each_site_and_source_keeps_its_own_numbers(parsely: Config) -> None:
    keys = {
        cache_key(parsely),
        cache_key(replace(parsely, parsely_site_id="other.test")),
        cache_key(replace(parsely, source="direct", site="northstar.test")),
        cache_key(
            replace(parsely, source="direct", site="northstar.test", view="commerce")
        ),
    }
    assert len(keys) == 4
    # Every fetch has the posts, so both screens fall back on the same numbers.
    assert cache_key(replace(parsely, view="posts")) == cache_key(parsely)


def test_a_missing_setting_is_named_before_any_request(parsely: Config) -> None:
    for field, name in (
        ("parsely_site_id", "PARSELY_SITE_ID"),
        ("parsely_api_secret", "PARSELY_API_SECRET"),
        ("parsely_time_zone", "PARSELY_TIME_ZONE"),
    ):
        with pytest.raises(ConfigError, match=f"Missing {name}"):
            build_service(replace(parsely, **{field: None}))
    with pytest.raises(ConfigError, match="SOP_VIEW=stats"):
        build_service(replace(parsely, view="commerce"))


def test_a_period_needs_as_many_days_as_it_adds_up(parsely: Config) -> None:
    with pytest.raises(ConfigError, match="SOP_SERIES_DAYS to 7 or more"):
        build_service(replace(parsely, period="7-days"))
    build_service(replace(parsely, period="7-days", series_days=7))


def test_a_cache_is_reused_only_with_every_day_asked_for(parsely: Config) -> None:
    """A reader's period can be longer than its server's own, so a server goes
    by SOP_SERIES_DAYS. The reader cannot know how many days that is."""
    assert build_service(replace(parsely, series_days=14)).days == 14
    reader = replace(parsely, source="url", source_url="https://stats.example")
    assert build_service(replace(reader, period="7-days")).days == 7


def test_login_is_only_for_wordpress_com(parsely: Config) -> None:
    del parsely
    with pytest.raises(ConfigError, match="PARSELY_API_SECRET"):
        run(["login"])


@responses.activate
@pytest.mark.parametrize(
    ("view", "period"), [("stats", "today"), ("stats", "7-days"), ("posts", "7-days")]
)
def test_a_push_end_to_end_from_parsely(
    view: str,
    period: str,
    parsely: Config,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Real client, cache, render and upload. A second push that day asks only
    for today and yesterday; an outage sends the last numbers; a refused secret
    stops the push, and neither shows it."""
    monkeypatch.setattr("sop.parsely.time.sleep", Mock())
    monkeypatch.setattr(sys, "argv", ["sop", "push"])
    monkeypatch.setenv("SOP_VIEW", view)
    monkeypatch.setenv("SOP_PERIOD", period)
    monkeypatch.setenv("SOP_SERIES_DAYS", "9")
    monkeypatch.setenv("SOP_PANEL", "trmnl-bwry")
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setattr(
        sop.cli, "read_schedule", lambda: ScheduleState(True, False, "")
    )
    credentials = {"apikey": "northstar.test", "secret": SECRET}
    match = [matchers.query_param_matcher(credentials, strict_match=False)]
    days = responses.get(CHANNELS, json=answer(website(1842)), match=match)
    sections = responses.get(SECTIONS, json=answer(section(2311)), match=match)
    posts = responses.get(POSTS, json=answer(post("Tides", 9)), match=match)
    uploads = responses.post(WEBHOOK, json={"data": {"message": "ok"}})

    def push() -> tuple[int | str | None, str]:
        with pytest.raises(SystemExit) as done:
            sop.cli.main()
        streams = capsys.readouterr()
        return done.value.code, streams.out + streams.err + caplog.text

    status, output = push()
    assert status == 0 and "Sent the trmnl-bwry screen for northstar.test" in output
    assert (days.call_count, sections.call_count, posts.call_count) == (9, 9, 3)
    snapshot = SnapshotCache(parsely.cache_dir, key=cache_key(parsely)).load()
    assert snapshot is not None
    sent = Image.open(BytesIO(uploads.calls[0].request.body))
    drawn = render(snapshot, PROFILES["trmnl-bwry"], view=view, period=period)
    assert sent.convert("RGB").tobytes() == drawn.convert("RGB").tobytes()

    assert push()[0] == 0
    assert (days.call_count, sections.call_count, posts.call_count) == (11, 11, 6)

    responses.replace(responses.GET, CHANNELS, status=503)
    status, output = push()
    assert status == 0 and "Could not fetch fresh stats" in output
    assert uploads.call_count == 3
    assert SECRET not in output

    responses.replace(responses.GET, CHANNELS, json=refusal(403))
    status, output = push()
    assert status == 1 and "PARSELY_API_SECRET" in output
    assert uploads.call_count == 3, "a refused secret sends no picture"
    assert SECRET not in output
    for path in (tmp_path / "cache").iterdir():
        assert SECRET not in path.name + path.read_text()

    monkeypatch.setattr(sys, "argv", ["sop", "check"])
    assert SECRET not in push()[1]


@responses.activate
@pytest.mark.parametrize("view", ["stats", "posts"])
def test_serve_passes_a_parsely_snapshot_on(
    view: str, parsely: Config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A second `sop` draws the same frame from the first one's JSON."""
    responses.get(CHANNELS, json=answer(website(1842)))
    responses.get(SECTIONS, json=answer(section(2311)))
    responses.get(POSTS, json=answer(post("Tides", 9)))
    server = create_app(
        build_service(parsely), bearer_token=None, cache_max_age=3600
    ).test_client()
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    responses.get(
        "https://stats.example/v1/stats.json", body=server.get("/v1/stats.json").data
    )
    frames = []
    for source in ("parsely", "url"):
        monkeypatch.setenv("SOP_SOURCE", source)
        output = tmp_path / f"{source}.png"
        command = ["render", "--panel", "trmnl", "--view", view, "-o", str(output)]
        assert run(command) == 0
        frames.append(Image.open(output).tobytes())
    assert frames[0] == frames[1]
    served = server.get(f"/v1/screen.png?panel=trmnl&view={view}")
    assert Image.open(BytesIO(served.data)).tobytes() == frames[0]


def test_only_parsely_has_top_posts(
    parsely: Config, snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The posts screen names the setting to change, before a login is read or
    once another `sop serve` turns out to have none."""
    wordpress = replace(parsely, source="direct", site="northstar.test", view="posts")
    with pytest.raises(ConfigError, match=r"SOP_VIEW=stats.*SOP_SOURCE=parsely"):
        build_service(wordpress)

    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    with responses.RequestsMock() as mock:
        mock.get("https://stats.example/v1/stats.json", json=snapshot.to_public_json())
        with pytest.raises(ConfigError, match=r"no top posts.*SOP_SOURCE=parsely"):
            run(["render", "--panel", "trmnl", "--view", "posts", "-o", "unused.png"])


def test_only_wordpress_com_has_a_store(
    parsely: Config, snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Parse.ly `sop serve` cannot be told to send the orders."""
    del parsely
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    payload = replace(snapshot, commerce=None).to_public_json()
    with responses.RequestsMock() as mock:
        mock.get("https://stats.example/v1/stats.json", json=payload)
        with pytest.raises(ConfigError, match=r"must read WordPress\.com"):
            run(["render", "--panel", "trmnl", "--view", "commerce", "-o", "no.png"])


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("PARSELY_API_SECRET", "", "Missing PARSELY_API_SECRET"),
        ("SOP_VIEW", "commerce", "not a store's orders"),
        ("SOP_PERIOD", "30-days", "SOP_SERIES_DAYS to 30 or more"),
    ],
)
def test_an_unusable_setting_leaves_no_failed_push_behind(
    name: str,
    value: str,
    message: str,
    parsely: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`sop check` names the setting itself, and would go on repeating the
    failure once it is filled in."""
    monkeypatch.setenv(name, value)
    monkeypatch.setenv("SOP_PANEL", "trmnl")
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", WEBHOOK)
    with pytest.raises(ConfigError, match=message):
        run(["push"])
    assert not failure_note(parsely.cache_dir, WEBHOOK).exists()
