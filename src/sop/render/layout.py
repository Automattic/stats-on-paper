"""The compact and large layouts for every view."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from PIL import Image, ImageDraw, ImageFont

from sop.models import (
    PERIODS,
    Commerce,
    DayOrders,
    DayPoint,
    StatsSnapshot,
    TopPost,
    Totals,
)
from sop.render.assets import load_font, logo_image
from sop.render.chart import (
    bar_sparkline,
    draw_chart_legend,
    grouped_bar_chart,
    sales_bar_chart,
    views_bar_chart,
)
from sop.render.format import (
    AGED_AFTER_SECONDS,
    CURRENCY_SYMBOLS,
    compact_count,
    safe_percent,
    safe_ratio,
    site_domain,
    source_label,
    time_per_view,
    trend_period_label,
    updated_label,
    whole_minutes,
    whole_units,
)
from sop.render.output import quantize
from sop.render.palette import BACKGROUND, LayoutColors, PanelProfile, layout_colors
from sop.render.text import (
    draw_right_text,
    drawable_text,
    fit_middle_text,
    fit_start_text,
    font_to_fit,
    text_width,
)

# What a view draws inside the frame's header and footer, given the panel size
# and the period its figures cover.
_Body = Callable[
    [ImageDraw.ImageDraw, StatsSnapshot, LayoutColors, tuple[int, int], str], None
]


class UnsupportedView(ValueError):
    """The view does not exist, or this snapshot cannot fill it."""


class MissingDays(UnsupportedView):
    """The snapshot has fewer days than the period adds up."""


@dataclass(frozen=True)
class _Money:
    units: int
    prefix: str


# A day of a series, whatever it counts.
_Row = TypeVar("_Row", DayPoint, DayOrders)
# A count, an amount, or text already written out, such as 1.5× or —.
_Figure = int | _Money | str


def _amount(label: str, amount: float, currency: str) -> tuple[str, _Figure]:
    """A label over an amount in whole units, after its currency's symbol. A
    currency without a symbol is named in the label, SALES · CHF over 546, so
    its code costs the figure none of its size."""

    symbol = CURRENCY_SYMBOLS.get(currency)
    if symbol is None:
        label = f"{label} · {currency}"
    return label, _Money(units=whole_units(amount), prefix=symbol or "")


def render(
    snapshot: StatsSnapshot,
    profile: PanelProfile,
    *,
    view: str = "stats",
    period: str = "today",
    now: datetime | None = None,
) -> Image.Image:
    """Render a snapshot without network, configuration, or panel access."""

    try:
        draw_compact, draw_large = VIEWS[view]
    except KeyError:
        raise UnsupportedView(
            f"Unknown view {view!r}. Choose one of: {', '.join(VIEWS)}."
        ) from None
    if period not in PERIODS:
        raise UnsupportedView(
            f"Unknown period {period!r}. Choose one of: {', '.join(PERIODS)}."
        )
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
        _draw_compact_chrome(image, draw, snapshot, colors, period, delayed, crisp)
        draw_compact(draw, snapshot, colors, profile.size, period)
    else:
        _draw_large_chrome(image, draw, snapshot, colors, period, delayed, crisp)
        draw_large(draw, snapshot, colors, profile.size, period)
    return quantize(image, profile)


def _require_commerce(snapshot: StatsSnapshot) -> Commerce:
    # Worded in snapshot terms: the renderer does not know which setting
    # would have fetched the orders.
    if snapshot.commerce is None:
        raise UnsupportedView("This snapshot has no commerce data.")
    return snapshot.commerce


def _require_posts(snapshot: StatsSnapshot, period: str) -> list[TopPost]:
    if snapshot.posts is None:
        raise UnsupportedView("This snapshot has no top posts.")
    return snapshot.posts[period]


def _period_days(snapshot: StatsSnapshot, rows: list[_Row], period: str) -> list[_Row]:
    """The rows of the period's days, which must all be there: a total that
    lacks some would pass for a quiet period."""

    days = PERIODS[period]
    first = snapshot.date - timedelta(days=days - 1)
    covered = [row for row in rows if first <= row.date <= snapshot.date]
    if len(covered) < days:
        raise MissingDays(f"This snapshot has {len(covered)} of the last {days} days.")
    return covered


def _period_totals(snapshot: StatsSnapshot, period: str) -> Totals:
    """The period's traffic. Its visitors are each day's added up, as in the
    7- and 30-day highlights of WordPress.com, so someone who came on two days
    counts twice."""

    if period == "today":
        return snapshot.today
    days = _period_days(snapshot, snapshot.series, period)
    counts_visitors = snapshot.today.visitors is not None
    return Totals(
        views=sum(day.views for day in days),
        visitors=sum(day.visitors or 0 for day in days) if counts_visitors else None,
        likes=None,
        comments=None,
        engaged_minutes=(
            round(sum(day.engaged_minutes or 0 for day in days), 2)
            if snapshot.today.engaged_minutes is not None
            else None
        ),
    )


def _period_orders(snapshot: StatsSnapshot, period: str) -> tuple[int, float]:
    """The period's orders and sales."""

    commerce = _require_commerce(snapshot)
    if period == "today":
        return commerce.orders, commerce.sales
    days = _period_days(snapshot, commerce.series, period)
    # Added as they are, 30 days of $1.15 come to just under $34.50. No currency
    # has more than four decimals.
    return sum(day.orders for day in days), round(sum(day.sales for day in days), 4)


def _draw_header(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    period: str,
    *,
    at: tuple[int, int],
    right: int,
    domain_font: ImageFont.FreeTypeFont,
    period_font: ImageFont.FreeTypeFont,
) -> None:
    """The site's domain, giving way to the period on the same baseline. Today
    goes unnamed: the footer dates it."""

    left, y = at
    room = right - left
    if period != "today":
        label = trend_period_label(PERIODS[period], compact=False)
        drop = domain_font.getmetrics()[0] - period_font.getmetrics()[0]
        draw_right_text(draw, right, y + drop, label, font=period_font, fill=colors.ink)
        room -= text_width(draw, label, period_font) + round(domain_font.size)
    draw.text(
        at,
        fit_middle_text(draw, site_domain(snapshot.site), domain_font, room),
        fill=colors.ink,
        font=domain_font,
    )


def _draw_compact_chrome(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    period: str,
    delayed: bool,
    crisp: bool,
) -> None:
    """The site's domain over a rule, and a footer of provider and fetch time."""

    width = image.width
    margin = 7
    right = width - margin
    footer_top = 98
    footer_font = load_font("bold", 9)

    _draw_header(
        draw,
        snapshot,
        colors,
        period,
        at=(margin, 2),
        right=right,
        domain_font=load_font("bold", 10),
        period_font=load_font("regular", 9),
    )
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
    period: str,
) -> None:
    """Views, their daily trend, and visitors or engaged minutes."""

    views, second, _ = _traffic_figures(_period_totals(snapshot, period))
    _draw_compact_figures(
        draw,
        colors,
        size[0],
        hero=views,
        trend=[point.views for point in snapshot.series],
        trend_name="VIEWS",
        second=second,
    )


def _draw_commerce_compact(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
    period: str,
) -> None:
    """Sales, their daily trend, and orders."""

    commerce = _require_commerce(snapshot)
    orders, sales = _period_orders(snapshot, period)
    _draw_compact_figures(
        draw,
        colors,
        size[0],
        hero=_amount("SALES", sales, commerce.currency),
        trend=[whole_units(row.sales) for row in commerce.series],
        trend_name="SALES",
        second=("ORDERS", orders),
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
    period: str,
    delayed: bool,
    crisp: bool,
) -> None:
    """The site's domain, and a footer of provider and fetch time."""

    width, height = image.size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    footer_font = load_font("bold", max(12, round(16 * scale)))

    _draw_header(
        draw,
        snapshot,
        colors,
        period,
        at=(margin, round(22 * scale)),
        right=right,
        domain_font=load_font("bold", max(14, round(20 * scale))),
        period_font=load_font("bold", max(12, round(16 * scale))),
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
    period: str,
) -> None:
    """The traffic figures over a daily chart of views, beside visitors where
    the source counts them."""

    width, height = size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin
    _draw_headlines(
        draw,
        _traffic_figures(_period_totals(snapshot, period)),
        colors=colors,
        margin=margin,
        right=right,
        scale=scale,
    )

    title_y, chart_top, chart_bottom = _chart_rows(height, scale)
    counts_visitors = snapshot.today.visitors is not None
    draw_chart = grouped_bar_chart if counts_visitors else views_bar_chart
    drawn = draw_chart(
        draw,
        snapshot.series,
        bounds=(margin, chart_top, right, chart_bottom),
        colors=colors,
        scale=scale,
    )
    name = "DAILY TRAFFIC" if counts_visitors else "DAILY VIEWS"
    _draw_chart_title(
        draw,
        f"{trend_period_label(len(drawn), compact=False)} · {name}",
        legend=counts_visitors,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )


def _traffic_figures(totals: Totals) -> list[tuple[str, _Figure]]:
    """The three traffic figures. A source that counts no visitors has the time
    people spent reading instead."""

    if totals.visitors is None:
        return [
            ("VIEWS", totals.views),
            ("ENGAGED MINUTES", whole_minutes(totals.engaged_minutes)),
            ("TIME / VIEW", time_per_view(totals.engaged_minutes, totals.views)),
        ]
    return [
        ("VIEWS", totals.views),
        ("VISITORS", totals.visitors),
        ("VIEWS / VISITOR", safe_ratio(totals.views, totals.visitors)),
    ]


def _draw_posts_large(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
    period: str,
) -> None:
    """The traffic figures over the period's top posts and their views."""

    posts = _require_posts(snapshot, period)
    width, height = size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin

    _draw_headlines(
        draw,
        _traffic_figures(_period_totals(snapshot, period)),
        colors=colors,
        margin=margin,
        right=right,
        scale=scale,
    )
    title_y, _, _ = _chart_rows(height, scale)
    _draw_chart_title(
        draw,
        "TOP POSTS · VIEWS",
        legend=False,
        colors=colors,
        margin=margin,
        right=right,
        y=title_y,
        scale=scale,
    )
    top = title_y + round(30 * scale)
    _draw_post_rows(
        draw,
        posts[:5],
        colors=colors,
        margin=margin,
        right=right,
        top=top,
        row_height=(round(height * 0.89) - top) // 5,
        font_size=round(20 * scale),
    )


def _draw_posts_compact(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
    period: str,
) -> None:
    """The period's top posts and their views, without the traffic figures."""

    posts = _require_posts(snapshot, period)
    draw.text(
        (7, 20), "TOP POSTS · VIEWS", fill=colors.muted, font=load_font("regular", 9)
    )
    _draw_post_rows(
        draw,
        posts[:4],
        colors=colors,
        margin=7,
        right=size[0] - 7,
        top=33,
        row_height=16,
        font_size=10,
    )


def _draw_post_rows(
    draw: ImageDraw.ImageDraw,
    posts: list[TopPost],
    *,
    colors: LayoutColors,
    margin: int,
    right: int,
    top: int,
    row_height: int,
    font_size: int,
) -> None:
    """A row per post under a rule: its rank, its title, and its views."""

    title_font = load_font("regular", font_size)
    count_font = load_font("bold", font_size)
    inset = (row_height - round(font_size * 1.2)) // 2
    title_left = margin + round(font_size * 1.4)
    if not posts:
        draw.text(
            (margin, top + inset),
            "No posts to show yet",
            fill=colors.muted,
            font=title_font,
        )
    for index, post in enumerate(posts):
        y = top + index * row_height
        draw.line((margin, y, right, y), fill=colors.divider)
        y += inset
        views = f"{post.views:,}"
        views_left = right - text_width(draw, views, count_font)
        title = fit_start_text(
            draw,
            drawable_text(post.title, title_font) or "(title cannot be shown)",
            title_font,
            views_left - font_size - title_left,
        )
        draw.text((margin, y), str(index + 1), fill=colors.views, font=count_font)
        draw.text((title_left, y), title, fill=colors.ink, font=title_font)
        draw_right_text(draw, right, y, views, font=count_font, fill=colors.ink)


def _draw_commerce_large(
    draw: ImageDraw.ImageDraw,
    snapshot: StatsSnapshot,
    colors: LayoutColors,
    size: tuple[int, int],
    period: str,
) -> None:
    """Sales, orders, and conversion over a daily sales chart, as WooCommerce's
    own apps lead."""

    commerce = _require_commerce(snapshot)
    currency = commerce.currency
    orders, sales = _period_orders(snapshot, period)
    visitors = _period_totals(snapshot, period).visitors or 0
    width, height = size
    scale = min(width / 800, height / 480)
    margin = round(32 * scale)
    right = width - margin

    _draw_headlines(
        draw,
        [
            _amount("SALES", sales, currency),
            ("ORDERS", orders),
            # Orders can outnumber the visitors counted, a renewal or an order
            # taken by hand among them, so the rate stops at 100% as it does
            # in WooCommerce's apps.
            (
                "CONVERSION",
                safe_percent(min(orders, visitors), visitors),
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
    the others flush right in their columns. The values share the size that
    the longest of them needs."""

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
    fitted = [
        _fit_figure(
            draw,
            value,
            start_size=font_size,
            min_size=min_size,
            max_width=column,
        )
        for _, value in figures
    ]
    value_font = min((font for _, font in fitted), key=lambda font: font.size)
    for index, ((left, column_right), (label, _), (text, _)) in enumerate(
        zip(columns, figures, fitted, strict=True)
    ):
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
    taller for its width gives the extra height to the chart.
    """

    title_y = round(187 * scale)
    bottom = round(height * 0.79)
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


VIEWS: dict[str, tuple[_Body, _Body]] = {
    "stats": (_draw_compact, _draw_large),
    "commerce": (_draw_commerce_compact, _draw_commerce_large),
    "posts": (_draw_posts_compact, _draw_posts_large),
}
