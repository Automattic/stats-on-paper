from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from record_render_hashes import frame_key, render_frames

from sop.models import Commerce, DayOrders, DayPoint, StatsSnapshot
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
from sop.render.layout import VIEWS, UnsupportedView, _fit_figure, _Money, _rail_details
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


def test_every_frame_matches_the_recorded_reference() -> None:
    """The guard for refactors. Re-record only for an intended visual change,
    in the same commit: uv run python tests/record_render_hashes.py"""
    path = Path(__file__).parent / "fixtures" / "render-hashes.json"
    table: dict[str, dict[str, object]] = json.loads(path.read_text(encoding="utf-8"))
    # A key removed from the table must fail, not silently reduce coverage.
    assert set(table) == {f"{view}/{name}" for view in VIEWS for name in PROFILES}

    for view, name, image in render_frames():
        assert frame_key(image) == table[f"{view}/{name}"], (view, name)
        palette = set(PROFILES[name].colors)
        assert set(pixel_values(image.convert("RGB"))) <= palette, (view, name)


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
        replace(snapshot, source="parsely"),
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
    for case in cases:
        for view in VIEWS:
            for name, profile in PROFILES.items():
                image = render(case, profile, view=view)

                assert image.size == profile.size
                colors = set(pixel_values(image.convert("RGB")))
                assert colors <= set(profile.colors), (view, name)


def test_only_a_known_provider_gets_its_brand(snapshot: StatsSnapshot) -> None:
    """An unknown source gets neutral ink, not Jetpack's green, and every
    spelling of a provider is branded, inked, and railed alike."""
    spectra = PROFILES["impression-7in3"]
    unknown = render(replace(snapshot, source="custom-source"), spectra)
    inks = Counter(pixel_values(unknown.convert("RGB")))
    assert inks[(48, 135, 74)] == 0
    assert inks[(35, 82, 170)] > 0

    rail = [label for label, _ in _rail_details(snapshot, snapshot.series)]
    for spelling in ("Jetpack", "wordpress.com"):
        same = replace(snapshot, source=spelling)
        assert source_label(spelling) == "Jetpack Stats"
        assert layout_colors(spectra, spelling) == layout_colors(spectra, "wpcom")
        assert [label for label, _ in _rail_details(same, same.series)] == rail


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


@pytest.mark.parametrize("view", sorted(VIEWS))
def test_a_windowed_render_matches_the_window_rendered_alone(
    view: str, snapshot: StatsSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Caption, chart, and rail describe the days drawn and nothing else."""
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
        # Unbranded, so the rail shows the period's high, average, and days.
        return replace(
            snapshot, series=series[-count:], commerce=store, source="custom"
        )

    shown: list[int] = []
    for profile in ("trmnl", "waveshare-10in3"):
        full = render(snapshot_of(365), PROFILES[profile], view=view)
        shown.append(windows[-1])
        alone = render(snapshot_of(shown[-1]), PROFILES[profile], view=view)

        assert full.tobytes() == alone.tobytes(), (view, profile)
    assert min(shown) < 365, "nothing was windowed"


def test_a_view_the_snapshot_cannot_fill_is_refused(snapshot: StatsSnapshot) -> None:
    with pytest.raises(UnsupportedView, match="Unknown view 'orders'"):
        render(snapshot, PROFILES["trmnl"], view="orders")

    storeless = replace(snapshot, commerce=None)
    with pytest.raises(UnsupportedView, match="no commerce data"):
        render(storeless, PROFILES["trmnl"], view="commerce")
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


def test_rail_figures_never_run_into_each_other(snapshot: StatsSnapshot) -> None:
    crowded = replace(
        snapshot,
        yesterday=replace(snapshot.yesterday, views=1_842_357),
        today=replace(snapshot.today, views=2_104_998, visitors=1_402_311),
    )
    image = render(crowded, PROFILES["waveshare-10in3"]).convert("RGB")
    scale = min(1872 / 800, 1404 / 480)
    margin = round(32 * scale)
    column = (1872 - 2 * margin) / 4
    rail_top = round(1404 * 0.76) + round(30 * scale)
    figure = round(38 * scale)

    # Each column's last pixels stay blank, or its figure ran into the next.
    for index in range(4):
        edge = round(margin + (index + 1) * column) - 1
        gutter = image.crop((edge - 3, rail_top, edge + 1, rail_top + figure))
        assert set(pixel_values(gutter)) == {(255, 255, 255)}, index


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

    # Ten days of 0.15 make 1.50, which rounds up, though float addition
    # gives 1.4999999999999998.
    days = [
        DayOrders(date(2026, 7, 18) + timedelta(days=offset), 1, 0.15)
        for offset in range(10)
    ]
    cents = replace(snapshot, commerce=Commerce(1, 0.15, "USD", days))
    drawn.clear()
    render(cents, PROFILES["trmnl-x"], view="commerce")
    assert {"PERIOD SALES", "$2"} <= set(drawn), drawn


def test_a_figure_without_a_value_is_a_dash_not_a_zero(
    snapshot: StatsSnapshot, drawn: dict[str, tuple[float, float]]
) -> None:
    """A zero would read as measured."""
    assert snapshot.commerce is not None
    empty = replace(snapshot, series=[], commerce=None, source="custom")
    assert dict(_rail_details(empty, [])) == {
        "VIEWS 26 JUL": 1630,
        "PERIOD HIGH": "—",
        "DAILY AVERAGE": "—",
        "DAYS SHOWN": 0,
    }
    jetpack = replace(empty, source="wpcom")
    assert dict(_rail_details(jetpack, []))["PERIOD HIGH"] == "—"

    unvisited = replace(snapshot, today=replace(snapshot.today, visitors=0))
    no_orders = replace(
        snapshot,
        commerce=replace(
            snapshot.commerce,
            orders=0,
            sales=0.0,
            series=[
                *snapshot.commerce.series[:-1],
                replace(snapshot.commerce.series[-1], orders=0, sales=0.0),
            ],
        ),
    )
    for case, panel, view in (
        (empty, "trmnl-x", "stats"),
        (unvisited, "trmnl", "commerce"),
        (no_orders, "trmnl-x", "commerce"),
    ):
        drawn.clear()
        render(case, PROFILES[panel], view=view)
        assert "—" in drawn, (panel, view)
