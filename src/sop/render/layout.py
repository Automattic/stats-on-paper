"""The compact and large layouts for every view."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from PIL import Image, ImageDraw, ImageFont

from sop.models import Commerce, DayPoint, StatsSnapshot
from sop.render.assets import load_font, logo_image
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
    source_label,
    total_amount,
    trend_period_label,
    updated_label,
    whole_units,
)
from sop.render.output import quantize
from sop.render.palette import BACKGROUND, LayoutColors, PanelProfile, layout_colors
from sop.render.text import draw_right_text, fit_middle_text, font_to_fit, text_width

# What a view draws inside the frame's header and footer, given the panel size.
_Body = Callable[
    [ImageDraw.ImageDraw, StatsSnapshot, LayoutColors, tuple[int, int]], None
]


class UnsupportedView(ValueError):
    """The view does not exist, or this snapshot cannot fill it."""


@dataclass(frozen=True)
class _Money:
    units: int
    prefix: str


# A count, an amount, or text already written out, such as 1.5× or —.
_Figure = int | _Money | str


def _amount(label: str, amount: float | None, currency: str) -> tuple[str, _Figure]:
    """A label over an amount in whole units, after its currency's symbol, or
    over "—" for no amount. A currency without a symbol is named in the label,
    SALES · CHF over 546, so its code costs the figure none of its size."""

    symbol = CURRENCY_SYMBOLS.get(currency)
    if symbol is None:
        label = f"{label} · {currency}"
    if amount is None:
        return label, "—"
    return label, _Money(units=whole_units(amount), prefix=symbol or "")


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
    delayed = int((current - snapshot.fetched_at).total_seconds()) > AGED_AFTER_SECONDS

    image = Image.new("RGB", profile.size, BACKGROUND)
    draw = ImageDraw.Draw(image)
    crisp = profile.kind != "grayscale"
    if crisp:
        # On a sparse palette an anti-aliased edge lands nearer red than
        # black, and on one bit it is cut at half ink, which takes whole
        # strokes from 9 px text. So text is drawn aliased.
        draw.fontmode = "1"
    colors = layout_colors(profile, snapshot.source)
    if profile.size[1] <= 160:
        _draw_compact_chrome(image, draw, snapshot, colors, delayed, crisp)
        draw_compact(draw, snapshot, colors, profile.size)
    else:
        _draw_large_chrome(image, draw, snapshot, colors, delayed, crisp)
        draw_large(draw, snapshot, colors, profile.size)
    return quantize(image, profile)


def _require_commerce(snapshot: StatsSnapshot) -> Commerce:
    # Worded in snapshot terms: the renderer does not know which setting
    # would have fetched the orders.
    if snapshot.commerce is None:
        raise UnsupportedView("This snapshot has no commerce data.")
    return snapshot.commerce


def _draw_compact_chrome(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    delayed: bool,
    crisp: bool,
) -> None:
    """The site's domain over a rule, and a footer of provider and fetch time."""

    width = image.width
    margin = 7
    right = width - margin
    footer_top = 98
    domain_font = load_font("bold", 10)
    footer_font = load_font("bold", 9)

    domain = fit_middle_text(
        draw, site_domain(snapshot.site), domain_font, right - margin
    )
    draw.text((margin, 2), domain, fill=colors.ink, font=domain_font)
    draw.line((margin, 16, right, 16), fill=colors.divider, width=1)

    draw.line((0, footer_top, width - 1, footer_top), fill=colors.footer_rule, width=2)
    logo = logo_image(snapshot.source, height=20, color=colors.brand, crisp=crisp)
    brand_x = margin
    if logo is not None:
        image.paste(logo, (brand_x, footer_top + 2), logo)
        brand_x += logo.width + 4
    updated = updated_label(snapshot, delayed=delayed, compact=True)
    updated_font = footer_font if delayed else load_font("regular", 9)
    # The provider's name gives way to the fetch time.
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
        fill=colors.alert if delayed else colors.muted,
    )


def _draw_compact(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
) -> None:
    """Views, their daily trend, and visitors."""

    _draw_compact_figures(
        draw,
        colors,
        size[0],
        hero=("VIEWS", snapshot.today.views),
        trend=[point.views for point in snapshot.series],
        trend_name="VIEWS",
        second=("VISITORS", snapshot.today.visitors),
    )


def _draw_commerce_compact(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
) -> None:
    """Sales, their daily trend, and orders."""

    commerce = _require_commerce(snapshot)
    _draw_compact_figures(
        draw,
        colors,
        size[0],
        hero=_amount("SALES", commerce.sales, commerce.currency),
        trend=[whole_units(row.sales) for row in commerce.series],
        trend_name="SALES",
        second=("ORDERS", commerce.orders),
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
    """The hero figure beside its daily trend, and a second figure below."""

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
        draw, trend, bounds=(chart_left, 37, right, 66), colors=colors
    )
    draw.text(
        (chart_left, 20),
        f"{trend_period_label(drawn, compact=True)} · {trend_name}",
        fill=colors.muted,
        font=label_font,
    )

    label, value = second
    draw.text((margin, 76), label, fill=colors.muted, font=label_font)
    text, fitted = _fit_figure(
        draw, value, start_size=19, min_size=11, max_width=right - 90
    )
    draw_right_text(draw, right, 70, text, font=fitted, fill=colors.ink)


def _draw_large_chrome(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    delayed: bool,
    crisp: bool,
) -> None:
    """The site's domain, and a footer of provider and fetch time."""

    width, height = image.size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    domain_font = load_font("bold", max(14, round(20 * scale)))
    footer_font = load_font("bold", max(12, round(16 * scale)))

    draw.text(
        (margin, round(22 * scale)),
        fit_middle_text(draw, site_domain(snapshot.site), domain_font, right - margin),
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
        crisp=crisp,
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
        updated_label(snapshot, delayed=delayed, compact=False),
        font=load_font("regular", max(11, round(15 * scale))),
        fill=colors.alert if delayed else colors.muted,
    )


def _draw_large(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
) -> None:
    """Views, visitors, and views per visitor over a daily chart of the pair."""

    width, height = size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    today = snapshot.today

    _draw_headlines(
        draw,
        [
            ("VIEWS", today.views),
            ("VISITORS", today.visitors),
            ("VIEWS / VISITOR", safe_ratio(today.views, today.visitors)),
        ],
        colors=colors,
        margin=margin,
        right=right,
        scale=scale,
    )

    title_y, chart_top, chart_bottom = _chart_rows(height, scale)
    drawn = grouped_bar_chart(
        draw,
        snapshot.series,
        bounds=(margin, chart_top, right, chart_bottom),
        colors=colors,
        scale=scale,
    )
    _draw_chart_title(
        draw,
        f"{trend_period_label(len(drawn), compact=False)} · DAILY TRAFFIC",
        legend=True,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )

    if height >= 900:
        _draw_detail_rail(
            draw, _rail_details(snapshot, drawn), colors, margin, right, height, scale
        )


def _draw_commerce_large(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
) -> None:
    """Sales, orders, and conversion over a daily sales chart, as WooCommerce's
    own apps lead."""

    commerce = _require_commerce(snapshot)
    currency = commerce.currency
    visitors = snapshot.today.visitors
    width, height = size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin

    _draw_headlines(
        draw,
        [
            _amount("SALES", commerce.sales, currency),
            ("ORDERS", commerce.orders),
            # Orders can outnumber the visitors counted, a renewal or an order
            # taken by hand among them, so the rate stops at 100% as it does
            # in WooCommerce's apps.
            (
                "CONVERSION",
                safe_percent(min(commerce.orders, visitors), visitors),
            ),
        ],
        colors=colors,
        margin=margin,
        right=right,
        scale=scale,
    )

    title_y, chart_top, chart_bottom = _chart_rows(height, scale)
    drawn = sales_bar_chart(
        draw,
        commerce.series,
        currency=currency,
        bounds=(margin, chart_top, right, chart_bottom),
        colors=colors,
        scale=scale,
    )
    _draw_chart_title(
        draw,
        f"{trend_period_label(len(drawn), compact=False)} · DAILY SALES",
        legend=False,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )

    if height >= 900:
        average = commerce.sales / commerce.orders if commerce.orders else None
        period = total_amount(row.sales for row in drawn) if drawn else None
        _draw_detail_rail(
            draw,
            [
                ("VISITORS", visitors),
                ("VIEWS", snapshot.today.views),
                _amount("AVG ORDER", average, currency),
                _amount("PERIOD SALES", period, currency),
            ],
            colors,
            margin,
            right,
            height,
            scale,
        )


def _draw_headlines(
    draw: ImageDraw.ImageDraw,
    figures: list[tuple[str, _Figure]],
    *,
    colors: LayoutColors,
    margin: int,
    right: int,
    scale: float,
) -> None:
    """Three figures, each a label over its value, the first flush left and
    the others flush right in their columns."""

    label_font = load_font("regular", max(11, round(15 * scale)))
    font_size = max(46, round(68 * scale))
    min_size = max(30, round(font_size * 0.62))
    label_y, value_y = round(67 * scale), round(86 * scale)
    gap = round(28 * scale)
    column = (right - margin - 2 * gap) // 3
    columns = [
        (margin, margin + column),
        (margin + column + gap, margin + 2 * column + gap),
        (margin + 2 * (column + gap), right),
    ]
    for index, ((left, column_right), (label, value)) in enumerate(
        zip(columns, figures, strict=True)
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

    The rows above the chart are spaced in the units of their type, so a panel
    taller for its width gives the extra height to the chart. The 1872x1404
    panel keeps its lower part for the detail rail.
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
    """The chart's caption, giving way to a legend at the right of its row."""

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
    """The figure as text, at the largest size that fits down to `min_size`.

    A count or an amount is written exactly while any such size holds it, and
    compacted only past that, so neighbouring figures never overprint.
    """

    def fitted(text: str) -> tuple[str, ImageFont.FreeTypeFont]:
        return text, font_to_fit(
            draw,
            text,
            weight="bold",
            start_size=start_size,
            min_size=min_size,
            max_width=max_width,
        )

    if isinstance(value, str):
        return fitted(value)
    units, prefix = (
        (value, "") if isinstance(value, int) else (value.units, value.prefix)
    )
    exact, font = fitted(f"{prefix}{units:,}")
    if text_width(draw, exact, font) <= max_width:
        return exact, font
    return fitted(prefix + compact_count(units))


def _rail_details(
    snapshot: StatsSnapshot, drawn: list[DayPoint]
) -> list[tuple[str, _Figure]]:
    """The detail rail's figures. A high, an average, or a day count covers
    only the days the chart drew, and with none drawn a high or an average is
    "—", not a zero that would read as measured."""

    views = [point.views for point in drawn]
    high = max(views) if views else "—"
    yesterday = (
        f"VIEWS {day_label(snapshot.date - timedelta(days=1)).upper()}",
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
        ("DAILY AVERAGE", round(sum(views) / len(views)) if views else "—"),
        ("DAYS SHOWN", len(drawn)),
    ]


def _draw_detail_rail(
    draw: ImageDraw.ImageDraw,
    details: Sequence[tuple[str, _Figure]],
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


VIEWS: dict[str, tuple[_Body, _Body]] = {
    "stats": (_draw_compact, _draw_large),
    "commerce": (_draw_commerce_compact, _draw_commerce_large),
}
