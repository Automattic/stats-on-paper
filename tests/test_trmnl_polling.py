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
from xml.etree import ElementTree

import pytest
import yaml
from liquid import DictLoader, Environment, StrictUndefined

from sop.render.format import AGED_AFTER_SECONDS

POLLING = Path(__file__).parents[1] / "trmnl" / "polling"
LAYOUTS = ["full", "half_horizontal", "half_vertical", "quadrant"]
# TRMNL supplies these; a stub is enough to prove the markup calls them
# correctly. Reaching for another TRMNL filter fails here until it is added.
TRMNL_FILTERS = {
    "number_with_delimiter": lambda value, *_: f"{int(value):,}",
    "append_random": lambda value: f"{value}-r4nd",
}
# TRMNL defines shared partials as `{% template name %}…{% endtemplate %}` and
# invokes them with `{% render "name" %}`. python-liquid has no `template`
# tag, so the partials are lifted out and registered by name, as in
# test_trmnl_templates.py.
_TEMPLATE_TAG = re.compile(
    r"{%-?\s*template\s+(\w+)\s*-?%}(.*?){%-?\s*endtemplate\s*-?%}", re.DOTALL
)


@pytest.fixture
def variables(fixture_dir: Path) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(
        (fixture_dir / "trmnl-polling.json").read_text(encoding="utf-8")
    )
    return payload


@pytest.fixture
def settings() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(
        (POLLING / "settings.yml").read_text(encoding="utf-8")
    )
    return loaded


def _render(variables: dict[str, Any], layout: str = "full") -> str:
    """The markup as TRMNL assembles it: shared prepended to the layout."""
    shared = (POLLING / "shared.liquid").read_text(encoding="utf-8")
    env = Environment(
        loader=DictLoader(dict(_TEMPLATE_TAG.findall(shared))),
        undefined=StrictUndefined,
    )
    env.filters.update(TRMNL_FILTERS)
    view = (POLLING / f"{layout}.liquid").read_text(encoding="utf-8")
    source = f"{_TEMPLATE_TAG.sub('', shared)}\n{view}"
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


@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_layout_shows_today(variables: dict[str, Any], layout: str) -> None:
    """A recipe can sit in a mashup, so each size TRMNL renders has the site,
    today's numbers and when they were fetched."""
    output = _render(variables, layout)

    assert "northstar.test" in output
    assert "1,842" in output
    assert "1,206" in output
    assert "Updated 14:34 UTC+2" in output


@pytest.mark.parametrize(
    ("layout", "named"),
    [
        ("full", True),
        ("half_horizontal", True),
        ("half_vertical", False),
        ("quadrant", False),
    ],
)
def test_a_narrow_footer_keeps_the_date_over_the_name(
    variables: dict[str, Any], layout: str, named: bool
) -> None:
    """A footer 400 pixels wide fits the fetch time and date or the name, not
    both. The date says how old the numbers are; the mark still says whose
    stats they are."""
    output = _render(variables, layout)

    assert "Updated 14:34 UTC+2 · 27 Jul" in output
    assert ("Jetpack Stats" in output) is named


@pytest.mark.parametrize(
    ("layout", "portrait"),
    [
        # Three four-digit numbers overlap on a TRMNL OG turned upright, so
        # the ratio moves under views and visitors.
        ("full", {"portrait:grid--cols-2", "portrait:col--span-2"}),
        # The chart beside the numbers would be a sliver; it goes below them.
        ("half_horizontal", {"portrait:layout--col"}),
        # A half or quarter of an upright OG is 240 pixels wide: one number
        # to a row.
        ("half_vertical", {"portrait:grid--cols-1"}),
        ("quadrant", {"portrait:grid--cols-1"}),
    ],
)
def test_an_upright_screen_stacks_what_would_collide(
    variables: dict[str, Any], layout: str, portrait: set[str]
) -> None:
    """TRMNL's recipe review previews TRMNL X upright as well as landscape,
    and a TRMNL OG can hang upright too."""
    parser = _Elements()
    parser.feed(_render(variables, layout))
    parser.close()

    assert portrait <= {name for classes, _ in parser.elements for name in classes}


def _lines_up_on_the_left(classes: list[str]) -> bool:
    """Whether a flex box starts what it holds at its left edge on a large
    screen lying sideways."""
    return "lg:landscape:flex--left" in classes or (
        "flex--left" in classes and "flex--right" not in classes
    )


@pytest.mark.parametrize(
    ("layout", "stack"),
    [
        # The numbers stack in a column of their own beside the chart.
        ("half_horizontal", "lg:landscape:flex--col"),
        # The quarter's grid takes one number to a row.
        ("quadrant", "lg:landscape:grid--cols-1"),
    ],
)
def test_a_large_screen_on_its_side_stacks_bigger_numbers(
    variables: dict[str, Any], layout: str, stack: str
) -> None:
    """A large screen's half and quarter, such as a TRMNL X's, are taller
    for their width than an OG's, and at an OG's size today's numbers sit in
    empty space. Lying sideways, a large screen stacks them one size up, each
    from the left edge: TRMNL's column classes centre what they stack, which
    would start numbers of different widths at different places. Upright, the
    half already sets its chart below the numbers and the quarter already
    stacks them, so both keep the OG's size."""
    parser = _Elements()
    parser.feed(_render(variables, layout))
    parser.close()
    values = [
        (classes, ancestors)
        for classes, ancestors in parser.elements
        if "value" in classes
    ]

    assert len(values) == 2
    for classes, ancestors in values:
        stacks = [index for index, outer in enumerate(ancestors) if stack in outer]
        assert "lg:landscape:value--xlarge" in classes
        assert len(stacks) == 1
        assert all(
            _lines_up_on_the_left(outer)
            for outer in ancestors[stacks[0] :]
            if "flex" in outer
        )


@pytest.mark.parametrize(
    "keeps",
    [
        # Lying sideways, a large screen stacks the numbers beside the chart.
        "lg:landscape:grow-0",
        # Upright, any screen sets the chart below the numbers.
        "portrait:grow-0",
    ],
)
def test_the_chart_takes_the_room_the_numbers_leave(
    variables: dict[str, Any], keeps: str
) -> None:
    """TRMNL's stretched layout shares a half equally between the numbers'
    column and the chart's, which leaves empty space beside or under the
    numbers. The numbers' column keeps to their size, and the chart's column
    takes the rest."""
    parser = _Elements()
    parser.feed(_render(variables, "half_horizontal"))
    parser.close()
    values = [ancestors for classes, ancestors in parser.elements if "value" in classes]
    # The chart's box stretches to the height its column leaves it.
    charts = [
        ancestors for classes, ancestors in parser.elements if "stretch-y" in classes
    ]

    assert len(values) == 2
    assert len(charts) == 1
    assert all(any(keeps in outer for outer in ancestors) for ancestors in values)
    assert not any(keeps in outer for outer in charts[0])


@pytest.mark.parametrize("layout", ["half_vertical", "quadrant"])
@pytest.mark.parametrize(
    ("today", "size"),
    [
        (["2026-07-27", 9999, 9999], "value--large"),
        (["2026-07-27", 12480, 3912], "lg:value--large"),
    ],
)
def test_a_narrow_column_sets_five_digits_a_size_down(
    variables: dict[str, Any], layout: str, today: list[Any], size: str
) -> None:
    """A tall half or quarter of a TRMNL OG lying sideways is 400 pixels
    wide, and five digits of views beside four of visitors overlap there at
    the larger size. From ten thousand views, which visitors never exceed,
    both numbers drop to TRMNL's default size on an OG and keep the larger
    one on a large screen, whose column has room for it."""
    variables["IDX_0"]["data"][-1] = today
    parser = _Elements()
    parser.feed(_render(variables, layout))
    parser.close()
    values = [set(classes) for classes, _ in parser.elements if "value" in classes]

    assert len(values) == 2
    assert all(
        classes & {"value--large", "lg:value--large"} == {size} for classes in values
    )


def test_the_chart_keeps_room_for_its_axis_labels(variables: dict[str, Any]) -> None:
    """Highcharts centres the top y-axis label on the top gridline, and the
    chart's box clips whatever reaches past it. So the chart keeps a label's
    height above the gridline, at the size TRMNL draws chart labels on this
    screen, which follows the device's text size where `px()` does not; and a
    few pixels on every other side, where the dates and the labels' left edge
    can reach the box."""
    output = _render(variables)
    spacing = re.search(r"spacing: \[([^\]]+)\]", output)

    assert spacing is not None
    top, *others = (side.strip() for side in spacing.group(1).split(","))
    assert re.search(
        rf"var {top} = parseFloat\(options\.yAxis\.labels\.style\.fontSize\);", output
    )
    assert len(others) == 3
    assert all(re.fullmatch(r"px\([1-9]\d*\)", side) for side in others)


@pytest.mark.parametrize(
    ("layout", "last"),
    [
        # The chart's box stretches to the height the layout leaves it.
        ("full", "stretch-y"),
        ("half_horizontal", "stretch-y"),
        ("half_vertical", "stretch-y"),
        ("quadrant", "value"),
    ],
)
def test_the_title_bar_is_the_only_footer(
    variables: dict[str, Any], layout: str, last: str
) -> None:
    """TRMNL's title bar closes every layout: what the layout shows, the chart
    or else today's numbers, ends right above it, with no rule of our own
    between."""
    parser = _Elements()
    parser.feed(_render(variables, layout))
    parser.close()
    inside = [
        classes
        for classes, ancestors in parser.elements
        if any("layout" in outer for outer in ancestors)
    ]

    assert last in inside[-1]


@pytest.mark.parametrize("layout", ["half_horizontal", "half_vertical"])
def test_the_half_layouts_chart_daily_views(
    variables: dict[str, Any], layout: str
) -> None:
    output = _render(variables, layout)

    assert _script_array(output, "sopViews") == [
        row[1] for row in variables["IDX_0"]["data"]
    ]
    assert "DAILY VIEWS" in output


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
    variables[index] = {"error": "unknown_blog", "message": "Unknown blog"}

    output = _render(variables)

    assert "Unknown blog" in output
    assert "1,842" not in output


@pytest.mark.parametrize(
    ("error", "advice"),
    [
        # No sign-in, or a sign-in for another site: WordPress.com answers both
        # the same way, and connecting again fixes both.
        (
            "unauthorized",
            "Connect WordPress.com in this plugin's settings, pick "
            "northstar.test, then choose Save.",
        ),
        (
            "unknown_blog",
            "WordPress.com has no site at northstar.test. Check the site "
            "address in this plugin's settings.",
        ),
        ("invalid_token", "Connect WordPress.com again in this plugin's settings."),
    ],
)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_an_error_says_how_to_fix_it(
    variables: dict[str, Any], error: str, advice: str, layout: str
) -> None:
    variables["IDX_0"] = {"error": error, "message": "WordPress.com's words"}

    output = _render(variables, layout)

    assert advice in output
    assert "1,842" not in output


def test_a_day_without_visitors_has_no_ratio(variables: dict[str, Any]) -> None:
    variables["IDX_0"]["data"][-1] = ["2026-07-27", 0, 0]

    assert "—" in _render(variables)


def test_a_missing_site_address_is_asked_for(variables: dict[str, Any]) -> None:
    variables["trmnl"]["plugin_settings"]["custom_fields_values"]["site"] = ""
    variables["IDX_0"] = {"error": "unknown_blog", "message": "Unknown blog"}

    assert "Add your site's address in this plugin's settings." in _render(variables)


@pytest.mark.parametrize(
    "typed",
    [
        "northstar.test",
        " Northstar.test ",
        "https://northstar.test/",
        "http://northstar.test/about/",
    ],
)
def test_the_site_address_is_read_however_it_is_typed(
    variables: dict[str, Any], settings: dict[str, Any], typed: str
) -> None:
    """People paste their site's address from the browser; WordPress.com wants
    the bare host."""
    variables["trmnl"]["plugin_settings"]["custom_fields_values"]["site"] = typed
    env = Environment(undefined=StrictUndefined)

    urls = env.from_string(settings["polling_url"]).render(site=typed).splitlines()

    assert [url.split("/stats/")[0] for url in urls] == [
        "https://public-api.wordpress.com/rest/v1/sites/northstar.test",
        "https://public-api.wordpress.com/rest/v1.1/sites/northstar.test",
    ]
    assert '<span class="title text--bold">northstar.test</span>' in _render(variables)


def test_settings_poll_what_the_markup_reads(settings: dict[str, Any]) -> None:
    assert settings["strategy"] == "polling"
    # One URL per line: IDX_0 and IDX_1, in that order. Visits must stay on
    # API v1, which accepts a stats-scope token.
    paths = [
        url.split("{{")[0] + url.split("}}")[1]
        for url in settings["polling_url"].splitlines()
    ]
    assert paths == [
        "https://public-api.wordpress.com/rest/v1/sites//stats/visits"
        "?unit=day&quantity=30&stat_fields=views,visitors",
        "https://public-api.wordpress.com/rest/v1.1/sites//stats/summary"
        "?period=day&num=1",
    ]


def test_settings_sign_in_with_wordpress_com(settings: dict[str, Any]) -> None:
    """TRMNL keeps the WordPress.com sign-in and adds the token to each request,
    so nobody copies a token and no form field holds one."""
    assert settings["oauth_enabled"] == "true"
    assert settings["oauth_authorize_url"] == (
        "https://public-api.wordpress.com/oauth2/authorize"
    )
    assert (
        settings["oauth_token_url"] == "https://public-api.wordpress.com/oauth2/token"
    )
    # One site's stats, read only: the least WordPress.com can grant.
    assert settings["oauth_scopes"] == "stats"
    # TRMNL splits polling headers on "&" and URL-decodes each value, so the
    # token is encoded to arrive intact whatever characters it holds.
    assert settings["polling_headers"] == (
        "authorization=Bearer {{ oauth_access_token | url_encode }}"
    )
    fields = settings["custom_fields"]
    assert [f["keyname"] for f in fields if f["field_type"] != "author_bio"] == ["site"]


def test_settings_describe_the_recipe(settings: dict[str, Any]) -> None:
    """What TRMNL's recipe review and linter ask of a published recipe."""
    assert settings["name"][0].isupper()
    assert len(settings["name"]) <= 50
    assert len(settings["description"]) <= 35
    (about,) = [f for f in settings["custom_fields"] if f["field_type"] == "author_bio"]
    # TRMNL's recipe page and the installer's settings show this text, and its
    # opening is the link preview. One text, so no second overview disagrees.
    assert "recipe_overview" not in settings
    text = re.sub(r"<[^>]+>", " ", about["description"])
    assert len(text.split()) >= 100
    assert text.startswith("Stats on Paper puts your WordPress.com or Jetpack site")
    # The recipe review asks for links as HTML anchors, not bare addresses.
    assert "http" not in re.sub(r'href="[^"]+"', "", about["description"])
    assert (
        'href="https://github.com/Automattic/stats-on-paper/issues"'
        in (about["description"])
    )
    assert about["github_url"] == "https://github.com/Automattic/stats-on-paper"
    assert "analytics" in about["category"].split(",")


def test_the_recipe_icon_is_the_mark_on_the_screen() -> None:
    """TRMNL lists a recipe by a square icon; it is the mark the title bar
    draws, so the listing and the screen look like one thing."""
    icon = ElementTree.parse(POLLING / "icon.svg").getroot()
    shared = (POLLING / "shared.liquid").read_text(encoding="utf-8")

    assert (icon.get("width"), icon.get("height")) == ("512", "512")
    _, _, width, height = icon.get("viewBox", "").split()
    assert width == height
    paths = [path.get("d") for path in icon.iter("{http://www.w3.org/2000/svg}path")]
    assert len(paths) == 2
    assert all(f'd="{d}"' in shared for d in paths)


def test_settings_refresh_every_two_hours_and_at_most_hourly(
    settings: dict[str, Any],
) -> None:
    """Each install picks its own rate; these are the default and the fastest
    it may pick."""
    assert settings["refresh_interval"] == 120
    assert settings["refresh_interval_floor"] == "60"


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


@pytest.mark.parametrize("layout", LAYOUTS)
def test_markup_follows_trmnl_recipe_lint(
    variables: dict[str, Any], layout: str
) -> None:
    """Rules from TRMNL's recipe linter (`trmnlp lint`) this markup could
    break: no `view` wrapper, few inline styles, Highcharts without
    animation and with random element ids, and the title bar beside the
    layout rather than inside it."""
    source = "".join(
        path.read_text(encoding="utf-8") for path in sorted(POLLING.glob("*.liquid"))
    )
    error = copy.deepcopy(variables)
    error["IDX_0"] = {"error": "unauthorized", "message": "user cannot view stats"}

    for case in (variables, error):
        parser = _Elements()
        parser.feed(_render(case, layout))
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
    assert "append_random" in source
