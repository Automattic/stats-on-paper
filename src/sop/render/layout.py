"""Responsive, editorial layouts for small and large e-ink panels."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from PIL import Image, ImageDraw, ImageFont

from sop.models import Commerce, DayOrders, DayPoint, StatsSnapshot
from sop.render.assets import load_font, logo_image, source_label
from sop.render.chart import (
    bar_sparkline,
    draw_chart_legend,
    grouped_bar_chart,
    sales_bar_chart,
)
from sop.render.format import (
    AGED_AFTER_SECONDS,
    CURRENCY_SYMBOLS,
    compact_count,
    day_label,
    provider,
    safe_percent,
    safe_ratio,
    site_domain,
    total_amount,
    trend_period_label,
    updated_label,
    whole_units,
)
from sop.render.output import quantize
from sop.render.palette import BACKGROUND, LayoutColors, PanelProfile, layout_colors
from sop.render.text import draw_right_text, fit_middle_text, font_to_fit, text_width

_Layout = Callable[
    [Image.Image, ImageDraw.ImageDraw, StatsSnapshot, int, LayoutColors, PanelProfile],
    None,
]


class UnsupportedView(ValueError):
    """The requested view does not exist, or this snapshot cannot fill it."""


@dataclass(frozen=True)
class _Money:
    """An amount in whole units of its currency, after the currency's symbol."""

    units: int
    prefix: str


def _money(amount: float, currency: str) -> _Figure:
    """An amount in whole units, after its currency's symbol where it has
    one. A currency without one is named in the label instead: `_priced`."""

    units = whole_units(amount)
    symbol = CURRENCY_SYMBOLS.get(currency)
    return units if symbol is None else _Money(units=units, prefix=symbol)


def _priced(label: str, currency: str) -> str:
    """The label of an amount. A currency written by its code is named here,
    SALES · CHF over 546, so its four characters cost the figure none of the
    size the figures beside it have."""

    return label if currency in CURRENCY_SYMBOLS else f"{label} · {currency}"


# A figure is a count, an amount, or text already written out, such as 1.5×.
_Figure = int | _Money | str


def render(
    snapshot: StatsSnapshot,
    profile: PanelProfile,
    *,
    view: str = "stats",
    now: datetime | None = None,
) -> Image.Image:
    """Render a snapshot without network, configuration, or panel access."""

    try:
        draw_compact, draw_large = VIEWS[view]
    except KeyError:
        raise UnsupportedView(
            f"Unknown view {view!r}. Choose one of: {', '.join(VIEWS)}."
        ) from None
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    age_seconds = max(
        0,
        int(
            (
                current.astimezone(UTC) - snapshot.fetched_at.astimezone(UTC)
            ).total_seconds()
        ),
    )

    image = Image.new("RGB", profile.size, BACKGROUND)
    draw = ImageDraw.Draw(image)
    if _crisp(profile):
        # A sparse colour palette has no safe home for anti-aliased grey: a
        # mid-grey pixel sits nearer red than black, so blended text edges
        # come out as red fringes. On one bit, blended edges are cut at half
        # ink instead, and at 9 px whole strokes go with them. Draw text
        # aliased instead of blending it and then repairing every pixel.
        draw.fontmode = "1"
    colors = layout_colors(profile, snapshot.source)
    body = draw_compact if profile.size[1] <= 160 else draw_large
    body(image, draw, snapshot, age_seconds, colors, profile)

    return quantize(image, profile)


def _require_commerce(snapshot: StatsSnapshot) -> Commerce:
    """The commerce views need order data; a snapshot may not carry any.

    Worded in snapshot terms: this module sits below the configuration seam
    and does not know which setting would have fetched the orders.
    """

    if snapshot.commerce is None:
        raise UnsupportedView("This snapshot has no commerce data.")
    return snapshot.commerce


def _crisp(profile: PanelProfile) -> bool:
    """Whether every drawn pixel must already be a palette colour."""

    return profile.kind in {"mono", "four-color", "spectra"}


def _draw_compact(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Views today, the daily views trend, and visitors as the second figure."""

    _draw_compact_chrome(image, draw, snapshot, age_seconds, colors, profile)
    _draw_compact_figures(
        draw,
        colors,
        image.width,
        hero=("VIEWS", snapshot.today.views),
        trend=[point.views for point in snapshot.series],
        trend_name="VIEWS",
        second=("VISITORS", snapshot.today.visitors),
    )


def _draw_compact_figures(
    draw: ImageDraw.ImageDraw,
    colors: LayoutColors,
    width: int,
    *,
    hero: tuple[str, _Figure],
    trend: list[int],
    trend_name: str,
    second: tuple[str, _Figure],
) -> None:
    """The hero figure beside its daily trend, which its caption names, and a
    second figure fitted to the space beside its label."""

    margin = 7
    right = width - margin
    chart_left = 133
    label_font = load_font("regular", 9)

    label, value = hero
    text, hero_font = _fit_figure(
        draw, value, start_size=41, min_size=24, max_width=chart_left - margin - 8
    )
    draw.text((margin, 20), label, fill=colors.muted, font=label_font)
    draw.text((margin - 2, 28), text, fill=colors.ink, font=hero_font)

    drawn = bar_sparkline(
        draw,
        trend,
        bounds=(chart_left, 37, right, 66),
        color=colors.views,
        current_color=colors.latest,
        empty_color=colors.muted,
    )
    period = trend_period_label(trend[-drawn:] if drawn else [], compact=True)
    draw.text(
        (chart_left, 20),
        f"{period} · {trend_name}",
        fill=colors.muted,
        font=label_font,
    )

    label, value = second
    draw.text((margin, 76), label, fill=colors.muted, font=label_font)
    text, fitted = _fit_figure(
        draw, value, start_size=19, min_size=11, max_width=right - 90
    )
    draw_right_text(draw, right, 70, text, font=fitted, fill=colors.ink)


def _draw_compact_chrome(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Site identity, rule, and the provider/freshness footer, for any view."""

    width, _ = image.size
    margin = 7
    right = width - margin
    footer_top = 98
    domain_font = load_font("bold", 10)
    footer_font = load_font("bold", 9)
    time_font = load_font("regular", 9)

    domain = fit_middle_text(
        draw,
        site_domain(snapshot.site.url, fallback=snapshot.site.name),
        domain_font,
        right - margin,
    )
    draw.text((margin, 2), domain, fill=colors.ink, font=domain_font)
    draw.line((margin, 16, right, 16), fill=colors.divider, width=1)

    draw.line((0, footer_top, width - 1, footer_top), fill=colors.footer_rule, width=2)
    logo = logo_image(
        snapshot.source, height=20, color=colors.brand, crisp=_crisp(profile)
    )
    brand_x = margin
    if logo is not None:
        image.paste(logo, (brand_x, footer_top + 2), logo)
        brand_x += logo.width + 4
    updated = updated_label(snapshot, age_seconds, compact=True)
    updated_font = footer_font if age_seconds > AGED_AFTER_SECONDS else time_font
    # The time, with its date and offset, comes first; the provider's name
    # gives way to it.
    name_room = right - text_width(draw, updated, updated_font) - 6 - brand_x
    draw.text(
        (brand_x, footer_top + 7),
        fit_middle_text(draw, source_label(snapshot.source), footer_font, name_room),
        fill=colors.ink,
        font=footer_font,
    )
    draw_right_text(
        draw,
        right,
        footer_top + 7,
        updated,
        font=updated_font,
        fill=colors.alert if age_seconds > AGED_AFTER_SECONDS else colors.muted,
    )


def _draw_commerce_compact(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Sales today, the daily sales trend, and orders as the second figure."""

    commerce = _require_commerce(snapshot)
    _draw_compact_chrome(image, draw, snapshot, age_seconds, colors, profile)
    _draw_compact_figures(
        draw,
        colors,
        image.width,
        hero=(
            _priced("SALES", commerce.currency),
            _money(commerce.sales, commerce.currency),
        ),
        trend=[whole_units(row.sales) for row in commerce.series],
        trend_name="SALES",
        second=("ORDERS", commerce.orders),
    )


def _draw_large(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Views, visitors, and views per visitor over a daily chart of the pair."""

    width, height = profile.size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    axis_font = load_font("regular", max(9, round(12 * scale)))

    _draw_large_chrome(image, draw, snapshot, age_seconds, colors, profile)
    _draw_headlines(
        draw,
        [
            ("VIEWS", snapshot.today.views),
            ("VISITORS", snapshot.today.visitors),
            (
                "VIEWS / VISITOR",
                safe_ratio(snapshot.today.views, snapshot.today.visitors),
            ),
        ],
        colors=colors,
        margin=margin,
        right=right,
        height=height,
        scale=scale,
    )

    title_y, chart_top, chart_bottom = _chart_rows(height, scale)
    plot_left, drawn = grouped_bar_chart(
        draw,
        snapshot.series,
        bounds=(margin, chart_top, right, chart_bottom),
        colors=colors,
        tick_font=axis_font,
        line_width=max(2, round(3 * scale)),
    )
    _draw_chart_title(
        draw,
        f"{trend_period_label(drawn, compact=False)} · DAILY TRAFFIC",
        legend=True,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )
    _draw_chart_dates(
        draw, drawn, plot_left, right, chart_bottom, axis_font, colors, scale
    )

    if height >= 900:
        _draw_detail_rail(
            draw, _rail_details(snapshot, drawn), colors, margin, right, height, scale
        )


def _draw_large_chrome(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Site identity and the footer, which names the day, for any large view."""

    width, height = profile.size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    domain_font = load_font("bold", max(14, round(20 * scale)))
    footer_font = load_font("bold", max(12, round(16 * scale)))
    timestamp_font = load_font("regular", max(11, round(15 * scale)))

    header_y = round(22 * scale)
    draw.text(
        (margin, header_y),
        fit_middle_text(
            draw,
            site_domain(snapshot.site.url, fallback=snapshot.site.name),
            domain_font,
            right - margin,
        ),
        fill=colors.ink,
        font=domain_font,
    )

    footer_top = round(height * (0.925 if height >= 900 else 0.90))
    draw.line(
        (0, footer_top, width - 1, footer_top),
        fill=colors.footer_rule,
        width=max(2, round(3 * scale)),
    )
    logo = logo_image(
        snapshot.source,
        height=max(20, round(26 * scale)),
        color=colors.brand,
        crisp=_crisp(profile),
    )
    brand_x = margin
    if logo is not None:
        image.paste(logo, (brand_x, footer_top + max(3, round(7 * scale))), logo)
        brand_x += logo.width + round(8 * scale)
    brand_y = footer_top + max(5, round(10 * scale))
    draw.text(
        (brand_x, brand_y),
        source_label(snapshot.source),
        fill=colors.ink,
        font=footer_font,
    )
    draw_right_text(
        draw,
        right,
        brand_y,
        updated_label(snapshot, age_seconds, compact=False),
        font=timestamp_font,
        fill=colors.alert if age_seconds > AGED_AFTER_SECONDS else colors.muted,
    )


def _draw_commerce_large(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    age_seconds: int,
    colors: LayoutColors,
    profile: PanelProfile,
) -> None:
    """Sales, orders, and the share of visitors who ordered, today, over a
    daily sales chart: what WooCommerce's own apps lead with."""

    commerce = _require_commerce(snapshot)
    width, height = profile.size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    axis_font = load_font("regular", max(9, round(12 * scale)))

    _draw_large_chrome(image, draw, snapshot, age_seconds, colors, profile)
    _draw_headlines(
        draw,
        [
            (
                _priced("SALES", commerce.currency),
                _money(commerce.sales, commerce.currency),
            ),
            ("ORDERS", commerce.orders),
            # Orders can outnumber the visitors counted: a renewal, an order
            # taken by hand, a visit the stats missed. WooCommerce's apps stop
            # the rate at 100%, and so does this.
            (
                "CONVERSION",
                safe_percent(
                    min(commerce.orders, snapshot.today.visitors),
                    snapshot.today.visitors,
                ),
            ),
        ],
        colors=colors,
        margin=margin,
        right=right,
        height=height,
        scale=scale,
    )

    title_y, chart_top, chart_bottom = _chart_rows(height, scale)
    plot_left, drawn = sales_bar_chart(
        draw,
        commerce.series,
        currency=commerce.currency,
        bounds=(margin, chart_top, right, chart_bottom),
        colors=colors,
        tick_font=axis_font,
        line_width=max(2, round(3 * scale)),
    )
    # One series needs no legend, so the title takes the full width.
    _draw_chart_title(
        draw,
        f"{trend_period_label(drawn, compact=False)} · DAILY SALES",
        legend=False,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )
    _draw_chart_dates(
        draw, drawn, plot_left, right, chart_bottom, axis_font, colors, scale
    )

    if height >= 900:
        _draw_detail_rail(
            draw,
            [
                ("VISITORS", snapshot.today.visitors),
                ("VIEWS", snapshot.today.views),
                (
                    _priced("AVG ORDER", commerce.currency),
                    _money(commerce.sales / commerce.orders, commerce.currency)
                    if commerce.orders
                    else None,
                ),
                (
                    _priced("PERIOD SALES", commerce.currency),
                    _money(total_amount(row.sales for row in drawn), commerce.currency)
                    if drawn
                    else None,
                ),
            ],
            colors,
            margin,
            right,
            height,
            scale,
        )


def _metric_columns(margin: int, right: int, scale: float) -> list[tuple[int, int]]:
    gap = round(28 * scale)
    column_width = (right - margin - 2 * gap) // 3
    return [
        (margin, margin + column_width),
        (margin + column_width + gap, margin + 2 * column_width + gap),
        (margin + 2 * (column_width + gap), right),
    ]


def _draw_chart_dates(
    draw: ImageDraw.ImageDraw,
    drawn: list[DayPoint] | list[DayOrders],
    plot_left: int,
    right: int,
    chart_bottom: int,
    axis_font: ImageFont.FreeTypeFont,
    colors: LayoutColors,
    scale: float,
) -> None:
    if not drawn:
        return
    date_y = chart_bottom + round(8 * scale)
    first, last = drawn[0].date, drawn[-1].date
    draw.text(
        (plot_left, date_y),
        f"{first.day} {first:%b}",
        fill=colors.muted,
        font=axis_font,
    )
    draw_right_text(
        draw, right, date_y, f"{last.day} {last:%b}", font=axis_font, fill=colors.muted
    )


def _draw_headlines(
    draw: ImageDraw.ImageDraw,
    figures: list[tuple[str, _Figure]],
    *,
    colors: LayoutColors,
    margin: int,
    right: int,
    height: int,
    scale: float,
) -> None:
    """The headline row: each figure a label over its value, the first flush
    left and the others flush right in their columns.

    A count is fitted exactly while any legible size holds it and compacted
    only past that, so two neighbouring values can never overprint.
    """

    label_font = load_font("regular", max(11, round(15 * scale)))
    font_size = max(46, round(68 * scale))
    min_size = max(30, round(font_size * 0.62))
    label_y, value_y = round(67 * scale), round(86 * scale)
    for index, ((left, column_right), (label, value)) in enumerate(
        zip(_metric_columns(margin, right, scale), figures, strict=True)
    ):
        text, value_font = _fit_figure(
            draw,
            value,
            start_size=font_size,
            min_size=min_size,
            max_width=column_right - left,
        )
        if index == 0:
            draw.text((left, label_y), label, fill=colors.ink, font=label_font)
            draw.text((left, value_y), text, fill=colors.ink, font=value_font)
        else:
            draw_right_text(
                draw, column_right, label_y, label, font=label_font, fill=colors.ink
            )
            draw_right_text(
                draw, column_right, value_y, text, font=value_font, fill=colors.ink
            )


def _chart_rows(height: int, scale: float) -> tuple[int, int, int]:
    """The chart title's row, the chart's top, and its bottom.

    The rows above the chart are set in the units of the type over them, like
    the header, so a panel taller for its width gives the extra to the chart.
    The 1872x1404 panel keeps the lower part for its detail rail.
    """

    title_y = round(187 * scale)
    bottom = round(height * (0.66 if height >= 900 else 0.79))
    return title_y, title_y + round(39 * scale), bottom


def _draw_chart_title(
    draw: ImageDraw.ImageDraw,
    title: str,
    *,
    legend: bool,
    colors: LayoutColors,
    margin: int,
    right: int,
    y: int,
    scale: float,
) -> None:
    """The chart's caption, with the legend at the right of the same row for
    a chart of two series. The caption gives way to the legend."""

    font = load_font("bold", max(11, round(15 * scale)))
    width = right - margin
    if legend:
        legend_left = draw_chart_legend(
            draw, right, y, colors=colors, font=font, scale=scale
        )
        width = max(0, legend_left - margin - round(16 * scale))
    draw.text(
        (margin, y),
        fit_middle_text(draw, title, font, width),
        fill=colors.muted,
        font=font,
    )


def _fit_figure(
    draw: ImageDraw.ImageDraw,
    value: _Figure,
    *,
    start_size: int,
    min_size: int,
    max_width: int,
) -> tuple[str, ImageFont.FreeTypeFont]:
    """Fit any figure: counts and amounts as `_fit_count` does, text as it is."""

    if isinstance(value, str):
        return value, font_to_fit(
            draw,
            value,
            weight="bold",
            start_size=start_size,
            min_size=min_size,
            max_width=max_width,
        )
    count, prefix = (
        (value, "") if isinstance(value, int) else (value.units, value.prefix)
    )
    return _fit_count(
        draw,
        count,
        prefix=prefix,
        start_size=start_size,
        min_size=min_size,
        max_width=max_width,
    )


def _fit_count(
    draw: ImageDraw.ImageDraw,
    count: int,
    *,
    prefix: str = "",
    start_size: int,
    min_size: int,
    max_width: int,
) -> tuple[str, ImageFont.FreeTypeFont]:
    """Fit an exact count, compacting it only when no legible size can hold it.

    `prefix`, such as a currency's symbol, stays in front either way.
    """

    exact = f"{prefix}{count:,}"
    font = font_to_fit(
        draw,
        exact,
        weight="bold",
        start_size=start_size,
        min_size=min_size,
        max_width=max_width,
    )
    if text_width(draw, exact, font) <= max_width:
        return exact, font
    compact = prefix + compact_count(count)
    return compact, font_to_fit(
        draw,
        compact,
        weight="bold",
        start_size=start_size,
        min_size=min_size,
        max_width=max_width,
    )


def _rail_details(
    snapshot: StatsSnapshot, drawn: list[DayPoint]
) -> list[tuple[str, int | None]]:
    """Facts for the detail rail, computed over the days the chart shows.

    A long series is windowed before drawing, so a period high or a day count
    taken from the full series would describe days the reader cannot see.
    With no days drawn, a high or an average has no value: None, not a zero
    that would read as measured.
    """

    views = [point.views for point in drawn]
    average = round(sum(views) / len(views)) if views else None
    high = max(views, default=None)
    yesterday = (
        f"VIEWS {day_label(snapshot.date - timedelta(days=1))}",
        snapshot.yesterday.views,
    )
    if provider(snapshot.source) == "jetpack":
        fourth = (
            ("ORDERS", snapshot.commerce.orders)
            if snapshot.commerce
            else ("PERIOD HIGH", high)
        )
        return [
            yesterday,
            ("LIKES", snapshot.today.likes),
            ("COMMENTS", snapshot.today.comments),
            fourth,
        ]
    return [
        yesterday,
        ("PERIOD HIGH", high),
        ("DAILY AVERAGE", average),
        ("DAYS SHOWN", len(drawn)),
    ]


def _draw_detail_rail(
    draw: ImageDraw.ImageDraw,
    details: Sequence[tuple[str, _Figure | None]],
    colors: LayoutColors,
    left: int,
    right: int,
    height: int,
    scale: float,
) -> None:
    rail_y = round(height * 0.76)
    label_font = load_font("regular", max(18, round(15 * scale)))
    value_size = max(34, round(38 * scale))
    column = (right - left) / len(details)
    gap = round(16 * scale)
    rule_y = rail_y - round(16 * scale)
    draw.line(
        (left, rule_y, right, rule_y),
        fill=colors.divider,
        width=max(1, round(scale)),
    )
    for index, (label, value) in enumerate(details):
        x = round(left + index * column)
        draw.text((x, rail_y), label, fill=colors.muted, font=label_font)
        if value is None:
            text, value_font = "—", load_font("bold", value_size)
        else:
            # Fitted like every other figure: at a fixed size a seven-digit
            # count prints into the next column and the two numbers merge.
            text, value_font = _fit_figure(
                draw,
                value,
                start_size=value_size,
                min_size=max(18, round(value_size * 0.55)),
                max_width=round(column) - gap,
            )
        draw.text(
            (x, rail_y + round(30 * scale)), text, fill=colors.ink, font=value_font
        )


VIEWS: dict[str, tuple[_Layout, _Layout]] = {
    "stats": (_draw_compact, _draw_large),
    "commerce": (_draw_commerce_compact, _draw_commerce_large),
}
