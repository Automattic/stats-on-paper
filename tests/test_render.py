from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw
from record_render_hashes import frame_key, from_parsely, render_frames

from sop.models import Commerce, DayOrders, DayPoint, StatsSnapshot, TopPost
from sop.render import render
from sop.render.chart import (
    MIN_PAIR_COLUMN,
    ChartFrame,
    _format_axis,
    bar_top,
    chart_ceiling,
    chart_frame,
    chart_ticks,
    sales_bar_chart,
)
from sop.render.format import compact_count, source_label, updated_label
from sop.render.layout import VIEWS, UnsupportedView, _fit_figure, _Money
from sop.render.output import pixel_values
from sop.render.palette import PROFILES, layout_colors
from sop.render.text import text_width

RED = (220, 38, 38)


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[float, float]]:
    """Each text a render draws, with its left and right edges."""
    texts: dict[str, tuple[float, float]] = {}
    real_text = ImageDraw.ImageDraw.text

    def recording(
        self: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, *args, **kwargs
    ) -> None:
        left, _, right, _ = self.textbbox(xy, text, font=kwargs.get("font"))
        texts[text] = (left, right)
        real_text(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", recording)
    return texts


def _today(posts: list[TopPost]) -> dict[str, list[TopPost]]:
    return {"today": posts, "7-days": [], "30-days": []}


def test_every_frame_matches_the_recorded_reference() -> None:
    """The guard for refactors. Re-record only for an intended visual change,
    in the same commit: uv run python tests/record_render_hashes.py"""
    path = Path(__file__).parent / "fixtures" / "render-hashes.json"
    table: dict[str, dict[str, object]] = json.loads(path.read_text(encoding="utf-8"))
    # A key removed from the table must fail, not silently reduce coverage.
    screens = (*VIEWS, "parsely", "stats-7-days", "posts-7-days")
    assert set(table) == {f"{screen}/{name}" for screen in screens for name in PROFILES}

    frames = list(render_frames())
    assert len(frames) == len(table), "every recorded frame is drawn"
    for screen, name, image in frames:
        assert frame_key(image) == table[f"{screen}/{name}"], (screen, name)
        palette = set(PROFILES[name].colors)
        assert set(pixel_values(image.convert("RGB"))) <= palette, (screen, name)


def test_a_figure_stays_exact_until_no_legible_size_holds_it() -> None:
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    def fit(value: int | _Money) -> str:
        text, font = _fit_figure(draw, value, start_size=68, min_size=42, max_width=226)
        assert text_width(draw, text, font) <= 226, text
        return text

    assert fit(1842) == "1,842"
    assert fit(123_456_789) == "123m"
    assert fit(_Money(units=12_345_679, prefix="$")) == "$12.3m"
    for value in (12_345_678, 1_234_567_890, 10**12):
        fit(value)
    # A compacted figure moves up a unit rather than read 1000k.
    assert [compact_count(value) for value in (1_234, 999_499, 999_500)] == [
        "1.2k",
        "999k",
        "1m",
    ]
    assert compact_count(999_500_000) == "1b"


def test_the_axis_starts_at_zero_and_ticks_only_whole_counts() -> None:
    upper = chart_ceiling([800, 1100])
    # From zero, a quiet band stays a quiet band rather than a collapse.
    heights = [100 - bar_top(value, upper, 0, 100) for value in (800, 1100)]
    assert heights[1] / heights[0] == pytest.approx(1100 / 800, rel=0.05)
    assert chart_ceiling([0, 0]) == 1.0

    assert chart_ticks(1.0) == (1.0, 0.0)
    assert chart_ticks(5.0) == (5.0, 0.0)
    assert chart_ticks(2_000.0) == (2_000.0, 1_000.0, 0.0)
    assert [_format_axis(value) for value in (2e9, 1.5e9, 1_200, 2_000)] == [
        "2b",
        "1.5b",
        "1.2k",
        "2k",
    ]
    with pytest.raises(ValueError, match="too large"):
        chart_ceiling([10**309])


def test_unusual_snapshots_render_in_the_panels_own_inks(
    snapshot: StatsSnapshot,
) -> None:
    """Inputs the reference frames do not cover."""
    assert snapshot.commerce is not None
    cases = [
        replace(snapshot, series=[], commerce=replace(snapshot.commerce, series=[])),
        replace(
            snapshot,
            series=[DayPoint(date=date(2026, 7, 27), views=0, visitors=0)],
            today=replace(snapshot.today, views=0, visitors=0),
        ),
        replace(snapshot, source="custom-source"),
        replace(
            snapshot,
            site=replace(
                snapshot.site,
                url="https://www.a-very-long-publication-name.example.test/path",
            ),
        ),
        replace(snapshot, today=replace(snapshot.today, views=10**12)),
    ]
    parsely = from_parsely(snapshot)
    parsely_cases = [
        replace(parsely, series=[], posts=_today([])),
        replace(parsely, posts=_today([TopPost("Ж☃" * 200, 10**12), TopPost("", 0)])),
        replace(parsely, today=replace(parsely.today, engaged_minutes=1e12)),
        replace(parsely, today=replace(parsely.today, engaged_minutes=None)),
    ]
    screens = [(case, view) for case in cases for view in ("stats", "commerce")]
    screens += [(case, view) for case in parsely_cases for view in ("stats", "posts")]
    for case, view in screens:
        for name, profile in PROFILES.items():
            image = render(case, profile, view=view)

            assert image.size == profile.size
            colors = set(pixel_values(image.convert("RGB")))
            assert colors <= set(profile.colors), (view, name)


def test_only_a_known_provider_gets_its_brand(snapshot: StatsSnapshot) -> None:
    """An unknown source gets neutral ink, not Jetpack's green, and every
    spelling of a provider is branded and inked alike."""
    spectra = PROFILES["impression-7in3"]
    unknown = render(replace(snapshot, source="custom-source"), spectra)
    inks = Counter(pixel_values(unknown.convert("RGB")))
    assert inks[(48, 135, 74)] == 0
    assert inks[(35, 82, 170)] > 0

    for spelling in ("Jetpack", "wordpress.com"):
        assert source_label(spelling) == "Jetpack Stats"
        assert layout_colors(spectra, spelling) == layout_colors(spectra, "wpcom")


def test_a_source_without_visitors_shows_engaged_time(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """The figures follow what the source counts, on both sizes of layout, and
    no frame names visitors it has none of."""
    render(snapshot, PROFILES["trmnl"])
    assert {"VISITORS", "VIEWS / VISITOR", "Jetpack Stats"} <= set(drawn)

    parsely = from_parsely(snapshot)
    for views, minutes, total, per_view in (
        (1842, 2311, "2,311", "1:15"),
        (60, 59.996, "60", "1:00"),
        (60, 5, "5", "0:05"),
        (6, 0.3, "<1", "0:03"),
        (60, 0, "0", "0:00"),
        (0, 0, "0", "—"),
        (60, None, "—", "—"),
    ):
        today = replace(parsely.today, views=views, engaged_minutes=minutes)
        for view in ("stats", "posts"):
            drawn.clear()
            render(replace(parsely, today=today), PROFILES["trmnl"], view=view)
            assert {"ENGAGED MINUTES", total, "TIME / VIEW", per_view} <= set(drawn)
            assert not any("VISITOR" in text for text in drawn)
        drawn.clear()
        render(replace(parsely, today=today), PROFILES["waveshare-2in13"])
        assert {"VIEWS", "ENGAGED MINUTES", total} <= set(drawn)


def test_a_period_adds_up_the_days_of_the_chart(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """Every figure covers the days the frame names, up to and with today, and
    the chart below keeps all of its own."""
    assert snapshot.commerce is not None
    days = [snapshot.date - timedelta(days=ago) for ago in range(29, -1, -1)]
    older, week = days[:-7], days[-7:]
    traffic = replace(
        snapshot,
        series=[DayPoint(day, views=100, visitors=50) for day in older]
        + [DayPoint(day, views=200, visitors=100) for day in week],
        commerce=replace(
            snapshot.commerce,
            series=[DayOrders(day, 1, 10) for day in older]
            + [DayOrders(day, 3, 50.4) for day in week],
        ),
    )
    parsely = replace(
        from_parsely(snapshot),
        series=[DayPoint(day, 100, None, engaged_minutes=125) for day in older]
        + [DayPoint(day, 200, None, engaged_minutes=250) for day in week],
        posts={
            "today": [TopPost("Tides", 7)],
            "7-days": [TopPost("Harbour", 77)],
            "30-days": [TopPost("Timetables", 777)],
        },
    )
    for period, label, cases in (
        (
            "7-days",
            "LAST 7 DAYS",
            (
                (traffic, "stats", ("1,400", "700", "2.0×")),
                (traffic, "commerce", ("$353", "21", "3.0%")),
                (parsely, "stats", ("1,400", "1,750", "1:15")),
                (parsely, "posts", ("1,400", "1,750", "1:15", "Harbour", "77")),
            ),
        ),
        (
            "30-days",
            "LAST 30 DAYS",
            (
                (traffic, "stats", ("3,700", "1,850", "2.0×")),
                (traffic, "commerce", ("$583", "44", "2.4%")),
                (parsely, "stats", ("3,700", "4,625", "1:15")),
                (parsely, "posts", ("3,700", "4,625", "1:15", "Timetables", "777")),
            ),
        ),
    ):
        for case, view, figures in cases:
            drawn.clear()
            render(case, PROFILES["trmnl"], view=view, period=period)
            assert {label, *figures} <= set(drawn), (view, period)
            if view != "posts":
                assert any(text.startswith("LAST 30 DAYS · DAILY") for text in drawn)
            assert "Tides" not in drawn

            drawn.clear()
            long = replace(
                case, site=replace(case.site, url=f"https://{'a' * 60}.test")
            )
            render(long, PROFILES["waveshare-2in13"], view=view, period=period)
            domain = next(text for text in drawn if text.endswith(".test"))
            assert drawn[domain][1] < drawn[label][0], "the domain gives way"
            # It has room for the first two figures, or for the posts alone.
            assert set(figures[3:] or figures[:2]) <= set(drawn), (view, period)

    drawn.clear()
    render(traffic, PROFILES["trmnl"])
    assert "1,842" in drawn and "LAST 30 DAYS" not in drawn, "today has no label"

    short = replace(traffic, series=traffic.series[-6:])
    stale = replace(traffic, series=traffic.series[-8:-1])
    gap = replace(traffic, series=[*traffic.series[:-4], *traffic.series[-3:]])
    for case in (short, stale, gap):
        with pytest.raises(UnsupportedView, match=r"6 of the last 7 days"):
            render(case, PROFILES["trmnl"], period="7-days")
    assert traffic.commerce is not None
    orders = replace(traffic.commerce, series=traffic.commerce.series[-6:])
    with pytest.raises(UnsupportedView, match=r"6 of the last 7 days"):
        render(
            replace(traffic, commerce=orders),
            PROFILES["trmnl"],
            view="commerce",
            period="7-days",
        )
    with pytest.raises(UnsupportedView, match="Unknown period 'week'"):
        render(traffic, PROFILES["trmnl"], period="week")


def test_a_period_rounds_its_total_once(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """Python 3.11 adds 30 days of 1.15 to a little under 34.5, and a dinar has
    three decimals."""
    assert snapshot.commerce is not None
    days = [snapshot.date - timedelta(days=ago) for ago in range(29, -1, -1)]
    for sales, currency, figure in (
        ([1.15] * 30, "USD", "$35"),
        ([1.499] + [0.0] * 29, "KWD", "1"),
    ):
        rows = [DayOrders(day, 9, sold) for day, sold in zip(days, sales, strict=True)]
        store = replace(
            snapshot,
            series=[DayPoint(day, views=20, visitors=20) for day in days],
            commerce=replace(snapshot.commerce, currency=currency, series=rows),
        )
        drawn.clear()
        render(store, PROFILES["trmnl"], view="commerce", period="30-days")
        assert figure in drawn, (currency, sorted(drawn))

    parsely = replace(
        from_parsely(snapshot),
        series=[DayPoint(day, 2, None, engaged_minutes=1.15) for day in days],
    )
    drawn.clear()
    render(parsely, PROFILES["trmnl"], period="30-days")
    assert "35" in drawn


def test_the_three_headline_figures_share_one_size(
    snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A figure that has to shrink takes the other two with it, or they would
    stand on three baselines and the shortest would look like the largest."""
    sizes: dict[str, float] = {}
    real_text = ImageDraw.ImageDraw.text

    def recording(self: ImageDraw.ImageDraw, xy: Any, text: str, *a, **k) -> None:
        sizes[text] = k["font"].size
        real_text(self, xy, text, *a, **k)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", recording)
    today = replace(snapshot.today, views=573_957, visitors=301_204)
    parsely = from_parsely(snapshot)
    read = replace(parsely.today, views=573_957, engaged_minutes=1_392_563)
    assert snapshot.commerce is not None
    store = replace(snapshot.commerce, sales=234_567.0, orders=9)
    for case, view, figures in (
        (replace(snapshot, today=today), "stats", ("573,957", "301,204", "1.9×")),
        (replace(snapshot, commerce=store), "commerce", ("$234,567", "9", "0.7%")),
        (replace(parsely, today=read), "posts", ("573,957", "1,392,563", "2:26")),
    ):
        for name, profile in PROFILES.items():
            if profile.size[1] <= 160:
                continue
            sizes.clear()
            render(case, profile, view=view)
            assert len({sizes[figure] for figure in figures}) == 1, (view, name)
            ordinary = max(46, round(68 * min(profile.size[0] / 800, 1)))
            assert sizes[figures[0]] < ordinary or profile.size[0] > 800, name


def test_top_posts_are_listed_in_order_and_fit_the_panel(
    snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A headline too long for its row keeps its start, and no row runs into
    its views, the next row, or the footer."""
    boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    real_text = ImageDraw.ImageDraw.text

    def recording(self: ImageDraw.ImageDraw, xy: Any, text: str, *a, **k) -> None:
        boxes.append((text, self.textbbox(xy, text, font=k.get("font"))))
        real_text(self, xy, text, *a, **k)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", recording)
    parsely = from_parsely(snapshot)
    posts = [TopPost(f"{n} {'gypsum quarry ' * 20}", 98_765 - n) for n in range(5)]
    for name, profile in PROFILES.items():
        boxes.clear()
        render(replace(parsely, posts=_today(posts)), profile, view="posts")
        titles = [(text, box) for text, box in boxes if "gypsum" in text]
        counts = {text: box for text, box in boxes if text.startswith("98,7")}

        shown = len(titles)
        assert shown == (4 if profile.size[1] <= 160 else 5), name
        assert [text[0] for text, _ in titles] == list("01234")[:shown], name
        footer = next(box for text, box in boxes if text == "Parse.ly")
        bottom = 0.0
        for n, (text, box) in enumerate(titles):
            assert text.endswith("…"), name
            assert box[2] < counts[f"{98_765 - n:,}"][0], name
            assert box[1] >= bottom, name
            bottom = box[3]
        assert bottom < footer[1], name

    # Characters the font lacks would draw as boxes; its own stars stay.
    boxes.clear()
    odd = [
        "\N{LARGE RED CIRCLE} LIVE: Bundes\N{SOFT HYPHEN}gericht",
        "★★★☆☆ Harbour \N{WHITE HEAVY CHECK MARK} Tales",
        "\N{LARGE RED CIRCLE}",
    ]
    render(
        replace(
            parsely, posts=_today([TopPost(title, 1) for title in [*odd, *"123456"]])
        ),
        PROFILES["trmnl"],
        view="posts",
    )
    texts = [text for text, _ in boxes]
    assert {"LIVE: Bundesgericht", "★★★☆☆ Harbour Tales"} <= set(texts)
    assert "(title cannot be shown)" in texts
    assert "6" not in texts, "another sop serve may send more posts than fit"

    # Measuring a very long title at every length would take seconds.
    measured = Mock(side_effect=text_width)
    monkeypatch.setattr("sop.render.text.text_width", measured)
    endless = replace(parsely, posts=_today([TopPost("gypsum" * 1_000, 1)]))
    render(endless, PROFILES["trmnl-x"], view="posts")
    assert sum(len(call.args[1]) > 200 for call in measured.call_args_list) == 1

    boxes.clear()
    render(replace(parsely, posts=_today([])), PROFILES["trmnl"], view="posts")
    assert "No posts to show yet" in dict(boxes)


@pytest.mark.parametrize("view", sorted(VIEWS))
def test_a_trmnl_x_shows_what_an_og_shows(
    view: str, snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A larger screen draws the same figures, each as often, only larger, so
    no second views figure or period figure sits beside today's."""
    texts: list[str] = []
    real_text = ImageDraw.ImageDraw.text

    def recording(self: ImageDraw.ImageDraw, xy: object, text: str, *a, **k) -> None:
        texts.append(text)
        real_text(self, xy, text, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", recording)
    drawn = {}
    if view == "posts":
        snapshot = from_parsely(snapshot)
    for name in ("trmnl", "trmnl-x"):
        texts.clear()
        render(snapshot, PROFILES[name], view=view)
        drawn[name] = Counter(texts)

    assert drawn["trmnl-x"] == drawn["trmnl"]


def test_a_single_count_is_visible_on_every_panel(snapshot: StatsSnapshot) -> None:
    """One view, or one visitor, draws ink that zero does not, even under the
    1872x1404 panel's six-pixel zero rule."""
    base = [
        DayPoint(date=date(2026, 8, 1), views=1100, visitors=900),
        DayPoint(date=date(2026, 8, 2), views=0, visitors=0),
    ]
    for profile in ("trmnl", "waveshare-10in3"):
        for views, visitors in ((1, 0), (1000, 1)):
            last = DayPoint(date=date(2026, 8, 3), views=views, visitors=visitors)
            without = replace(last, views=views if visitors else 0, visitors=0)
            frames = [
                render(replace(snapshot, series=[*base, day]), PROFILES[profile])
                for day in (last, without)
            ]

            assert frames[0].tobytes() != frames[1].tobytes(), (profile, last)


def test_a_delayed_refresh_turns_only_the_footer_red(snapshot: StatsSnapshot) -> None:
    late = snapshot.fetched_at + timedelta(hours=3)
    for name, footer_top in (
        ("waveshare-2in13-four-color", 98),
        ("trmnl-bwry", 432),
        ("impression-7in3", 432),
    ):
        profile = PROFILES[name]
        fresh = render(snapshot, profile, now=snapshot.fetched_at).convert("RGB")
        delayed = render(snapshot, profile, now=late).convert("RGB")
        above = (0, 0, profile.size[0], footer_top)

        assert RED not in set(pixel_values(fresh)), name
        assert RED in set(pixel_values(delayed)), name
        assert delayed.crop(above).tobytes() == fresh.crop(above).tobytes(), name


@pytest.mark.parametrize("view", ["stats", "commerce", "parsely"])
def test_a_windowed_render_matches_the_window_rendered_alone(
    view: str, snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Caption and chart describe the days drawn and nothing else."""
    import sop.render.chart as chart_module

    windows: list[int] = []
    real = chart_module.chart_frame

    def recording(*args: object, **kwargs: object) -> object:
        frame = real(*args, **kwargs)  # type: ignore[arg-type]
        windows.append(frame.days)
        return frame

    monkeypatch.setattr(chart_module, "chart_frame", recording)
    days = [date(2025, 9, 1) + timedelta(days=offset) for offset in range(365)]
    series = [
        DayPoint(day, 100 + (index * 37) % 900, 50 + (index * 13) % 400)
        for index, day in enumerate(days)
    ]
    orders = [
        DayOrders(day, 1 + (index * 7) % 40, index * 31.5)
        for index, day in enumerate(days)
    ]

    def snapshot_of(count: int) -> StatsSnapshot:
        store = Commerce(orders[-1].orders, orders[-1].sales, "USD", orders[-count:])
        shown = replace(snapshot, series=series[-count:], commerce=store)
        return from_parsely(shown) if view == "parsely" else shown

    shown: list[int] = []
    for profile in ("trmnl", "waveshare-10in3"):
        drawn_view = "commerce" if view == "commerce" else "stats"
        full = render(snapshot_of(365), PROFILES[profile], view=drawn_view)
        shown.append(windows[-1])
        alone = render(snapshot_of(shown[-1]), PROFILES[profile], view=drawn_view)

        assert full.tobytes() == alone.tobytes(), (view, profile)
    assert min(shown) < 365, "nothing was windowed"


def test_a_view_the_snapshot_cannot_fill_is_refused(snapshot: StatsSnapshot) -> None:
    with pytest.raises(UnsupportedView, match="Unknown view 'orders'"):
        render(snapshot, PROFILES["trmnl"], view="orders")

    storeless = replace(snapshot, commerce=None)
    with pytest.raises(UnsupportedView, match="no commerce data"):
        render(storeless, PROFILES["trmnl"], view="commerce")
    with pytest.raises(UnsupportedView, match="no top posts"):
        render(snapshot, PROFILES["trmnl"], view="posts")
    assert render(storeless, PROFILES["trmnl"]).size == (800, 480)


def test_the_chart_window_is_measured_for_the_days_it_draws() -> None:
    """The axis gutter is measured for the window drawn, so paired columns
    keep their minimum and an outlier scrolled out of view takes no room."""
    draw = ImageDraw.Draw(Image.new("RGB", (800, 480)))
    colors = layout_colors(PROFILES["trmnl"], "wpcom")
    days = [date(2025, 9, 1) + timedelta(days=offset) for offset in range(365)]

    def frame(values: list[list[int]]) -> ChartFrame:
        return chart_frame(
            draw,
            values,
            days,
            bounds=(32, 226, 768, 379),
            colors=colors,
            scale=1.0,
            min_column=MIN_PAIR_COLUMN,
        )

    wide = frame([[184_235_000, 92_117_500]] * 365)
    assert min(right - left for left, right in wide.columns) >= MIN_PAIR_COLUMN

    quiet = frame([[1, 1]] * 365)
    spike = frame([[1_000_000, 1_000_000], *[[1, 1]] * 364])
    assert spike.columns == quiet.columns


def test_dense_daily_sales_keep_a_gap_between_days() -> None:
    """A year of equal days, two or three pixels each, still reads as days
    rather than one solid block."""
    image = Image.new("RGB", (800, 480), "white")
    colors = layout_colors(PROFILES["trmnl"], "wpcom")
    rows = [
        DayOrders(date(2025, 7, 28) + timedelta(days=offset), 1, 10.0)
        for offset in range(365)
    ]
    shown = sales_bar_chart(
        ImageDraw.Draw(image),
        rows,
        currency="USD",
        bounds=(32, 226, 768, 379),
        colors=colors,
        scale=1.0,
    )

    inked = [image.getpixel((x, 377)) == colors.views for x in range(800)]
    bars = sum(1 for x in range(1, 800) if inked[x] and not inked[x - 1])
    assert len(shown) > 300
    assert bars >= len(shown)


def test_the_footer_dates_the_fetch_on_the_sites_clock(
    snapshot: StatsSnapshot,
) -> None:
    """A TRMNL keeps its last picture, so the footer names the fetch time and
    its date, never an age, on the clock the site's day is counted in."""
    assert [
        updated_label(snapshot, delayed=delayed, compact=compact)
        for delayed in (False, True)
        for compact in (False, True)
    ] == [
        "Updated 12:34 UTC · 27 Jul",
        "27 Jul 12:34 UTC",
        "Refresh delayed · 12:34 UTC · 27 Jul",
        "27 Jul 12:34",
    ]
    sydney = replace(
        snapshot,
        fetched_at=datetime(2026, 7, 26, 15, 0, tzinfo=UTC),
        utc_offset=timedelta(hours=10),
    )
    assert (
        updated_label(sydney, delayed=False, compact=False)
        == "Updated 01:00 UTC+10 · 27 Jul"
    )
    for offset, zone in (
        (timedelta(hours=5, minutes=45), "UTC+5:45"),
        (-timedelta(hours=9, minutes=30), "UTC-9:30"),
    ):
        moved = replace(snapshot, utc_offset=offset)
        assert updated_label(moved, delayed=False, compact=True).endswith(zone)


def test_a_long_provider_name_gives_way_to_the_compact_footer_time(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    # 23:59 at UTC+12:45, the widest time the footer prints.
    late = replace(
        snapshot,
        source="W" * 18,
        fetched_at=datetime(2026, 7, 27, 11, 14, 56, tzinfo=UTC),
        utc_offset=timedelta(hours=12, minutes=45),
    )
    render(late, PROFILES["waveshare-2in13"], now=late.fetched_at)

    name = next(text for text in drawn if text.startswith("WW"))
    assert drawn[name][1] < drawn["27 Jul 23:59 UTC+12:45"][0], name


def test_the_store_view_writes_amounts_in_the_stores_currency(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """Whole units, half a unit rounding up, after the currency's symbol. A
    currency without one is named in the label, so its code costs the figure
    none of its size."""
    assert snapshot.commerce is not None

    def store(sales: float, currency: str = "USD") -> StatsSnapshot:
        today = replace(snapshot.commerce.series[-1], sales=sales)
        series = [*snapshot.commerce.series[:-1], today]
        commerce = replace(
            snapshot.commerce, sales=sales, currency=currency, series=series
        )
        return replace(snapshot, commerce=commerce)

    for currency, label, amount, tick in (
        ("USD", "SALES", "$547", "$0"),
        ("EUR", "SALES", "€547", "€0"),
        ("CHF", "SALES · CHF", "547", "CHF 0"),
    ):
        for panel in ("waveshare-2in13", "trmnl"):
            drawn.clear()
            render(store(546.5, currency), PROFILES[panel], view="commerce")
            assert {label, amount, "ORDERS", "14"} <= set(drawn), (panel, drawn)
        # On the large panel: 14 orders from 1,206 visitors.
        assert {"CONVERSION", "1.2%", tick} <= set(drawn), drawn

    # Five digits stay exact, where "CHF 12,345" would have shrunk.
    drawn.clear()
    render(store(12345.0, "CHF"), PROFILES["trmnl"], view="commerce")
    assert {"SALES · CHF", "12,345"} <= set(drawn), drawn

    # Orders can outnumber the visitors counted; the rate stops at 100%.
    drawn.clear()
    few = replace(snapshot, today=replace(snapshot.today, visitors=2))
    render(few, PROFILES["trmnl"], view="commerce")
    assert "100.0%" in drawn


def test_a_figure_without_a_value_is_a_dash_not_a_zero(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """A zero would read as measured."""
    unvisited = replace(snapshot, today=replace(snapshot.today, visitors=0))
    parsely = from_parsely(snapshot)
    unviewed = replace(parsely, today=replace(parsely.today, views=0))
    for view in sorted(VIEWS):
        drawn.clear()
        quiet = unviewed if view == "posts" else unvisited
        render(quiet, PROFILES["trmnl"], view=view)
        assert "—" in drawn, view
