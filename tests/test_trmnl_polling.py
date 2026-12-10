"""The polling plugin's markup must draw WordPress.com's own answers.

TRMNL fetches WordPress.com itself and hands the markup the two responses as
`IDX_0` and `IDX_1`, beside its own `trmnl` namespace. A strict Liquid engine
renders against exactly those variables, so a template that reads a key
WordPress.com does not send fails here rather than drawing a blank.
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
# Per layout: whether the footer has room for the product's name beside the
# date, the classes that stack what would collide on an upright screen, and
# what ends right above TRMNL's title bar.
LAYOUTS = {
    # Three four-digit numbers overlap on an upright OG, so the ratio moves
    # under views and visitors.
    "full": (True, {"portrait:grid--cols-2", "portrait:col--span-2"}, "stretch-y"),
    # Upright, the chart beside the numbers would be a sliver; it goes below.
    "half_horizontal": (True, {"portrait:layout--col"}, "stretch-y"),
    # A footer 400 pixels wide fits the date or the name, and a half or quarter
    # of an upright OG is 240 pixels wide: one number to a row.
    "half_vertical": (False, {"portrait:grid--cols-1"}, "stretch-y"),
    "quadrant": (False, {"portrait:grid--cols-1"}, "value"),
}
# TRMNL supplies these; reaching for another TRMNL filter fails here.
TRMNL_FILTERS = {
    "number_with_delimiter": lambda value, *_: f"{int(value):,}",
    "append_random": lambda value: f"{value}-r4nd",
}
# TRMNL defines shared partials as `{% template name %}…{% endtemplate %}`,
# which python-liquid lacks, so they are lifted out and registered by name.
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


def _elements(variables: dict[str, Any], layout: str) -> _Elements:
    parser = _Elements()
    parser.feed(_render(variables, layout))
    parser.close()
    return parser


def test_draws_today_and_the_last_thirty_days(variables: dict[str, Any]) -> None:
    rows = variables["IDX_0"]["data"]
    views = [row[1] for row in rows]
    output = _render(variables)

    assert "1.5×" in output
    assert "LAST 30 DAYS" in output
    assert _script_array(output, "sopViews") == views
    assert _script_array(output, "sopVisitors") == [row[2] for row in rows]
    days = _script_array(output, "sopDays")
    assert (days[0], days[-1], len(days)) == ("28 Jun", "27 Jul", 30)
    for layout in ("half_horizontal", "half_vertical"):
        half = _render(variables, layout)
        assert _script_array(half, "sopViews") == views
        assert "DAILY VIEWS" in half

    # WordPress.com names its columns in `fields`; their order may change.
    variables["IDX_0"]["fields"] = ["period", "visitors", "views"]
    variables["IDX_0"]["data"] = [[day, vis, seen] for day, seen, vis in rows]
    output = _render(variables)
    assert _script_array(output, "sopViews")[-1] == 1842
    assert re.search(r"VIEWS</span>\s*<span[^>]*>1,842<", output)

    variables["IDX_0"]["data"][-1] = ["2026-07-27", 0, 0]
    assert "—" in _render(variables), "no ratio without visitors"


def test_the_chart_keeps_room_for_its_axis_labels(variables: dict[str, Any]) -> None:
    """Highcharts centres the top y-axis label on the top gridline and the box
    clips what reaches past it, so the chart keeps a label's height above it,
    at the size TRMNL draws chart labels, and a few pixels on other sides.
    `trmnlp lint` asks for no animation and random element ids."""
    output = _render(variables)
    spacing = re.search(r"spacing: \[([^\]]+)\]", output)

    assert spacing is not None
    top, *others = (side.strip() for side in spacing.group(1).split(","))
    assert re.search(
        rf"var {top} = parseFloat\(options\.yAxis\.labels\.style\.fontSize\);", output
    )
    assert len(others) == 3
    assert all(re.fullmatch(r"px\([1-9]\d*\)", side) for side in others)
    source = "".join(
        path.read_text(encoding="utf-8") for path in sorted(POLLING.glob("*.liquid"))
    )
    assert "highcharts" in source
    assert re.search(r"animation:\s{0,6}false", source)
    assert "append_random" in source


@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_layout_follows_trmnls_rules(
    variables: dict[str, Any], layout: str
) -> None:
    """A recipe can sit in a mashup, TRMNL's review previews TRMNL X upright,
    and `trmnlp lint` asks for no `view` wrapper, no inline styles, and the
    title bar beside the layout rather than inside it."""
    named, upright, last = LAYOUTS[layout]
    output = _render(variables, layout)
    assert "northstar.test" in output
    assert "1,842" in output
    assert "1,206" in output
    assert "Updated 14:34 UTC+2 · 27 Jul" in output
    assert ("Jetpack Stats" in output) is named

    parser = _elements(variables, layout)
    assert upright <= {name for classes, _ in parser.elements for name in classes}
    inside = [
        classes
        for classes, ancestors in parser.elements
        if any("layout" in outer for outer in ancestors)
    ]
    assert last in inside[-1], "no rule of our own above the title bar"

    error = copy.deepcopy(variables)
    error["IDX_0"] = {"error": "unauthorized", "message": "user cannot view stats"}
    for case in (variables, error):
        parser = _elements(case, layout)
        assert not any(
            name == "view" or name.startswith("view--")
            for classes, _ in parser.elements
            for name in classes
        )
        assert not parser.styles
        title_bars = [a for classes, a in parser.elements if "title_bar" in classes]
        assert len(title_bars) == 1
        assert not any("layout" in classes for classes in title_bars[0])


@pytest.mark.parametrize(
    ("layout", "stack"),
    [
        ("half_horizontal", "lg:landscape:flex--col"),
        ("quadrant", "lg:landscape:grid--cols-1"),
    ],
)
def test_a_large_screen_on_its_side_stacks_bigger_numbers(
    variables: dict[str, Any], layout: str, stack: str
) -> None:
    """A large screen's half and quarter are taller for their width than an
    OG's, so lying sideways they stack today's numbers one size up, each from
    the left edge: TRMNL's column classes centre what they stack."""
    parser = _elements(variables, layout)
    values = [(c, ancestors) for c, ancestors in parser.elements if "value" in c]

    assert len(values) == 2
    for classes, ancestors in values:
        stacks = [index for index, outer in enumerate(ancestors) if stack in outer]
        assert "lg:landscape:value--xlarge" in classes
        assert len(stacks) == 1
        assert all(
            "lg:landscape:flex--left" in outer
            or ("flex--left" in outer and "flex--right" not in outer)
            for outer in ancestors[stacks[0] :]
            if "flex" in outer
        )


def test_the_chart_takes_the_room_the_numbers_leave(
    variables: dict[str, Any],
) -> None:
    """TRMNL's stretched layout shares a half equally between the numbers and
    the chart. The numbers' column keeps to their size, sideways on a large
    screen or upright on any, and the chart takes the rest."""
    parser = _elements(variables, "half_horizontal")
    values = [ancestors for classes, ancestors in parser.elements if "value" in classes]
    charts = [a for classes, a in parser.elements if "stretch-y" in classes]

    assert len(values) == 2
    assert len(charts) == 1
    for keeps in ("lg:landscape:grow-0", "portrait:grow-0"):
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
    """In a 400-pixel column of an OG, five digits of views beside four of
    visitors overlap at the larger size; a large screen has room for it."""
    variables["IDX_0"]["data"][-1] = today
    parser = _elements(variables, layout)
    values = [set(classes) for classes, _ in parser.elements if "value" in classes]

    assert len(values) == 2
    assert all(
        classes & {"value--large", "lg:value--large"} == {size} for classes in values
    )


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
    clock. "Refresh delayed" uses the PNG renderer's threshold."""
    variables["IDX_1"]["utc_offset"] = utc_offset
    fetched = variables["trmnl"]["plugin_settings"]["data_fetched_utc"]

    for age, delayed in ((AGED_AFTER_SECONDS, False), (AGED_AFTER_SECONDS + 1, True)):
        variables["trmnl"]["system"]["timestamp_utc"] = fetched + age
        output = _render(variables)

        assert (f"Refresh delayed · {clock} · 27 Jul" in output) is delayed
        assert (f"Updated {clock} · 27 Jul" in output) is not delayed


@pytest.mark.parametrize(
    ("error", "advice"),
    [
        # No sign-in, or one for another site: connecting again fixes both.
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
def test_an_error_says_how_to_fix_it(
    variables: dict[str, Any], error: str, advice: str
) -> None:
    """TRMNL passes an error answer's body to the markup, so the screen says
    what WordPress.com said and what to do instead of drawing zeros."""
    for layout in LAYOUTS:
        for index in ("IDX_0", "IDX_1"):
            answers = copy.deepcopy(variables)
            answers[index] = {"error": error, "message": "WordPress.com's words"}
            output = _render(answers, layout)

            assert advice in output
            assert "1,842" not in output
            if layout == "full":
                assert "WordPress.com's words" in output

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


def test_settings_poll_and_sign_in_as_the_markup_needs(
    settings: dict[str, Any],
) -> None:
    """TRMNL keeps the WordPress.com sign-in and adds the token to each request,
    so nobody copies a token and no form field holds one."""
    assert settings["strategy"] == "polling"
    # One URL per line, IDX_0 then IDX_1. Visits stay on API v1, which accepts
    # a stats-scope token.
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
    assert settings["oauth_enabled"] == "true"
    assert settings["oauth_authorize_url"] == (
        "https://public-api.wordpress.com/oauth2/authorize"
    )
    assert (
        settings["oauth_token_url"] == "https://public-api.wordpress.com/oauth2/token"
    )
    # One site's stats, read only: the least WordPress.com can grant.
    assert settings["oauth_scopes"] == "stats"
    # TRMNL splits polling headers on "&" and URL-decodes each value.
    assert settings["polling_headers"] == (
        "authorization=Bearer {{ oauth_access_token | url_encode }}"
    )
    fields = settings["custom_fields"]
    assert [f["keyname"] for f in fields if f["field_type"] != "author_bio"] == ["site"]
    # Each install picks its own rate: the default, and the fastest it may pick.
    assert settings["refresh_interval"] == 120
    assert settings["refresh_interval_floor"] == "60"


def test_the_recipe_describes_itself_as_trmnl_asks(settings: dict[str, Any]) -> None:
    """What TRMNL's recipe review and linter ask of a published recipe."""
    assert settings["name"][0].isupper()
    assert len(settings["name"]) <= 50
    assert len(settings["description"]) <= 35
    (about,) = [f for f in settings["custom_fields"] if f["field_type"] == "author_bio"]
    # One text for the recipe page and the installer, so none disagrees.
    assert "recipe_overview" not in settings
    text = re.sub(r"<[^>]+>", " ", about["description"])
    assert len(text.split()) >= 100
    assert text.startswith("Stats on Paper puts your WordPress.com or Jetpack site")
    # Links as HTML anchors, not bare addresses.
    assert "http" not in re.sub(r'href="[^"]+"', "", about["description"])
    assert (
        'href="https://github.com/Automattic/stats-on-paper/issues"'
        in about["description"]
    )
    assert about["github_url"] == "https://github.com/Automattic/stats-on-paper"
    assert "analytics" in about["category"].split(",")

    # The listing's square icon is the mark the title bar draws.
    icon = ElementTree.parse(POLLING / "icon.svg").getroot()
    shared = (POLLING / "shared.liquid").read_text(encoding="utf-8")
    assert (icon.get("width"), icon.get("height")) == ("512", "512")
    _, _, width, height = icon.get("viewBox", "").split()
    assert width == height
    paths = [path.get("d") for path in icon.iter("{http://www.w3.org/2000/svg}path")]
    assert len(paths) == 2
    assert all(f'd="{d}"' in shared for d in paths)
