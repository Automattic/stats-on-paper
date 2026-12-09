"""The polling plugin's markup must draw WordPress.com's own answers.

For this plugin TRMNL fetches WordPress.com itself and hands the markup the two
responses as `IDX_0` and `IDX_1`, beside its own `trmnl` namespace. The fixture
holds exactly those variables, and a strict Liquid engine renders against it,
so a template that reads a key WordPress.com does not send fails here rather
than drawing a blank on the device.
"""

from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
import yaml
from liquid import Environment, StrictUndefined

from sop.render.format import AGED_AFTER_SECONDS

POLLING = Path(__file__).parents[1] / "trmnl" / "polling"
# TRMNL supplies these; a stub is enough to prove the markup calls them
# correctly. Reaching for another TRMNL filter fails here until it is added.
TRMNL_FILTERS = {
    "number_with_delimiter": lambda value, *_: f"{int(value):,}",
}
TOKEN = "not-a-real-token"


@pytest.fixture
def variables(fixture_dir: Path) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(
        (fixture_dir / "trmnl-polling.json").read_text(encoding="utf-8")
    )
    assert payload["trmnl"]["plugin_settings"]["custom_fields_values"][
        "wpcom_token"
    ] == (TOKEN)
    return payload


def _render(variables: dict[str, Any]) -> str:
    env = Environment(undefined=StrictUndefined)
    env.filters.update(TRMNL_FILTERS)
    source = (POLLING / "full.liquid").read_text(encoding="utf-8")
    return env.from_string(source).render(**variables)


def _script_array(output: str, name: str) -> list[Any]:
    match = re.search(rf"var {name} = (\[.*?\]);", output)
    assert match, name
    values: list[Any] = json.loads(match.group(1))
    return values


def test_draws_today_and_the_last_thirty_days(variables: dict[str, Any]) -> None:
    output = _render(variables)
    rows = variables["IDX_0"]["data"]

    assert "northstar.test" in output
    assert "1,842" in output
    assert "1,206" in output
    assert "1.5×" in output
    assert "LAST 30 DAYS" in output
    assert _script_array(output, "sopViews") == [row[1] for row in rows]
    assert _script_array(output, "sopVisitors") == [row[2] for row in rows]
    days = _script_array(output, "sopDays")
    assert (days[0], days[-1], len(days)) == ("28 Jun", "27 Jul", 30)


def test_columns_are_read_by_name(variables: dict[str, Any]) -> None:
    """WordPress.com names its columns in `fields`; the markup must not assume
    their order, or views and visitors would swap without a sign."""
    visits = variables["IDX_0"]
    visits["fields"] = ["period", "visitors", "views"]
    visits["data"] = [[day, visitors, views] for day, views, visitors in visits["data"]]

    output = _render(variables)

    assert _script_array(output, "sopViews")[-1] == 1842
    assert re.search(r"VIEWS</span>\s*<span[^>]*>1,842<", output)


@pytest.mark.parametrize(
    ("utc_offset", "clock"),
    [
        ("+02:00", "14:34 UTC+2"),
        ("+00:00", "12:34 UTC"),
        ("-03:30", "09:04 UTC-3:30"),
        ("+05:45", "18:19 UTC+5:45"),
        ("+12:00", "00:34 UTC+12"),
    ],
)
def test_the_footer_is_on_the_sites_clock(
    variables: dict[str, Any], utc_offset: str, clock: str
) -> None:
    """TRMNL gives the fetch time in UTC; the site's day is counted on its own
    clock, so that is the clock the footer names."""
    variables["IDX_1"]["utc_offset"] = utc_offset

    assert f"Updated {clock} · 27 Jul" in _render(variables)


def test_old_numbers_say_the_refresh_is_delayed(variables: dict[str, Any]) -> None:
    """The delayed warning uses the PNG renderer's threshold, so both screens
    agree on what "late" is."""
    fetched = variables["trmnl"]["plugin_settings"]["data_fetched_utc"]
    for age, delayed in ((AGED_AFTER_SECONDS, False), (AGED_AFTER_SECONDS + 1, True)):
        variables["trmnl"]["system"]["timestamp_utc"] = fetched + age

        output = _render(variables)

        assert ("Refresh delayed · 14:34 UTC+2" in output) is delayed, age
        assert ("Updated 14:34 UTC+2" in output) is not delayed, age


@pytest.mark.parametrize("index", ["IDX_0", "IDX_1"])
def test_an_error_from_wordpress_com_is_shown(
    variables: dict[str, Any], index: str
) -> None:
    """TRMNL passes an error answer's body to the markup, so the screen can say
    what WordPress.com said instead of drawing zeros."""
    variables[index] = {"error": "unauthorized", "message": "user cannot view stats"}

    output = _render(variables)

    assert "user cannot view stats" in output
    assert "1,842" not in output


def test_a_day_without_visitors_has_no_ratio(variables: dict[str, Any]) -> None:
    variables["IDX_0"]["data"][-1] = ["2026-07-27", 0, 0]

    assert "—" in _render(variables)


def test_the_token_never_reaches_the_screen(variables: dict[str, Any]) -> None:
    """The token sits in `trmnl.plugin_settings.custom_fields_values` beside the
    site address, which the markup does print."""
    error = copy.deepcopy(variables)
    error["IDX_0"] = {"error": "unauthorized", "message": "user cannot view stats"}

    for case in (variables, error):
        assert TOKEN not in _render(case)


def test_settings_poll_what_the_markup_reads() -> None:
    settings = yaml.safe_load((POLLING / "settings.yml").read_text(encoding="utf-8"))
    keynames = {field["keyname"]: field for field in settings["custom_fields"]}

    assert settings["strategy"] == "polling"
    assert settings["refresh_interval"] in {15, 30, 60, 120, 240, 360, 480, 720, 1440}
    # One URL per line: IDX_0 and IDX_1, in that order. Visits must stay on
    # API v1, which accepts a stats-scope token.
    assert settings["polling_url"].splitlines() == [
        "https://public-api.wordpress.com/rest/v1/sites/{{ site }}/stats/visits"
        "?unit=day&quantity=30&stat_fields=views,visitors",
        "https://public-api.wordpress.com/rest/v1.1/sites/{{ site }}/stats/summary"
        "?period=day&num=1",
    ]
    # TRMNL splits polling headers on "&" and URL-decodes each value, so the
    # token is encoded to arrive intact whatever characters it holds.
    assert settings["polling_headers"] == (
        "authorization=Bearer {{ wpcom_token | url_encode }}"
    )
    assert set(keynames) == {"site", "wpcom_token"}
    assert keynames["wpcom_token"]["field_type"] == "password"


class _Elements(HTMLParser):
    """Each element's classes and its ancestors' classes, and every style."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[list[str]] = []
        self.elements: list[tuple[list[str], list[list[str]]]] = []
        self.styles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        self.elements.append((classes, list(self.stack)))
        self.styles.extend(value or "" for name, value in attrs if name == "style")
        if tag not in {"path", "rect", "script"}:
            self.stack.append(classes)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        self.elements.append((classes, list(self.stack)))

    def handle_endtag(self, tag: str) -> None:
        if tag not in {"path", "rect", "script"} and self.stack:
            self.stack.pop()


def test_markup_follows_trmnl_recipe_lint(variables: dict[str, Any]) -> None:
    """Rules from TRMNL's recipe linter (`trmnlp lint`) this markup could
    break: no `view` wrapper, few inline styles, Highcharts without
    animation, and the title bar beside the layout rather than inside it."""
    source = (POLLING / "full.liquid").read_text(encoding="utf-8")
    error = copy.deepcopy(variables)
    error["IDX_0"] = {"error": "unauthorized", "message": "user cannot view stats"}

    for case in (variables, error):
        parser = _Elements()
        parser.feed(_render(case))
        parser.close()

        assert not any(
            name == "view" or name.startswith("view--")
            for classes, _ in parser.elements
            for name in classes
        )
        assert not parser.styles
        title_bars = [
            ancestors
            for classes, ancestors in parser.elements
            if "title_bar" in classes
        ]
        assert len(title_bars) == 1
        assert not any("layout" in classes for classes in title_bars[0])

    assert "highcharts" in source
    assert re.search(r"animation:\s{0,6}false", source)
