"""Zero-anchored bar charts sized to the pixels a panel actually has."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import ceil, floor, log10
from typing import TypeVar

from PIL import ImageDraw, ImageFont

from sop.models import DayOrders, DayPoint
from sop.render.assets import load_font
from sop.render.format import currency_prefix, day_label, whole_units
from sop.render.palette import LayoutColors
from sop.render.text import draw_right_text, font_height, text_width

# A paired column needs 3px per bar, 1px between them, 1px between days.
MIN_PAIR_COLUMN = 8
# A single bar needs itself and a separator.
MIN_SPARK_COLUMN = 2
# Past this a count is no real audience, and the float axis arithmetic below
# stops being exact.
MAX_PLOTTABLE_COUNT = 10**15

_Day = TypeVar("_Day")


@dataclass(frozen=True)
class ChartFrame:
    days: int
    upper: float
    columns: list[tuple[int, int]]


def chart_frame(
    draw: ImageDraw.ImageDraw,
    day_values: list[list[int]],
    dates: list[date],
    *,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
    scale: float,
    min_column: int,
    tick_prefix: str = "",
) -> ChartFrame:
    """Draw the axis, gridlines, zero rule, and first and last dates for one
    list of values per day, and return the axis top and the columns of the
    most recent days that fit."""

    left, top, right, bottom = bounds
    tick_font = load_font("regular", max(9, round(12 * scale)))
    if not day_values:
        draw.text((left, top), "No trend data", fill=colors.muted, font=tick_font)
        return ChartFrame(days=0, upper=0.0, columns=[])

    # The window and the axis labels depend on each other: a wider label
    # narrows the plot, which can shorten the window, which can change the
    # label. Measure each candidate window afresh, so an outlier the window
    # has already dropped takes no room from the days on screen.
    gutter = 0
    drawn = day_values
    for _ in range(3):
        ceiling = chart_ceiling([value for day in drawn for value in day])
        labels = [tick_prefix + _format_axis(value) for value in chart_ticks(ceiling)]
        gutter = max(text_width(draw, label, tick_font) for label in labels)
        candidate = visible_days(day_values, right - (left + gutter + 10), min_column)
        if candidate == drawn:
            break
        drawn = candidate
    plot_left = left + gutter + 10

    upper = chart_ceiling([value for day in drawn for value in day])
    ticks = chart_ticks(upper)
    for index, value in enumerate(ticks):
        y = round(top + index * (bottom - top) / (len(ticks) - 1))
        draw_right_text(
            draw,
            plot_left - 8,
            y - font_height(tick_font) // 2,
            tick_prefix + _format_axis(value),
            font=tick_font,
            fill=colors.muted,
        )
        gridline = [
            (x, y)
            for start in range(plot_left, right, 5)
            for x in (start, min(start + 1, right))
        ]
        draw.point(gridline, fill=colors.divider)

    # The zero rule owns the baseline row and the rows below it, and bars end
    # one row above, so no bar hides under the rule or repaints it.
    rule_height = max(1, round(3 * scale) - 1)
    draw.rectangle(
        (plot_left, bottom, right, bottom + rule_height - 1), fill=colors.ink
    )
    shown = dates[-len(drawn) :]
    date_y = bottom + round(8 * scale)
    draw.text(
        (plot_left, date_y), day_label(shown[0]), fill=colors.muted, font=tick_font
    )
    draw_right_text(
        draw, right, date_y, day_label(shown[-1]), font=tick_font, fill=colors.muted
    )
    return ChartFrame(
        days=len(drawn),
        upper=upper,
        columns=bar_columns(plot_left, right, len(drawn)),
    )


def grouped_bar_chart(
    draw: ImageDraw.ImageDraw,
    points: list[DayPoint],
    *,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
    scale: float,
) -> list[DayPoint]:
    """Draw each day's views, solid, beside its visitors, striped, and return
    the days drawn, so the caption names that window."""

    _left, top, _right, bottom = bounds
    frame = chart_frame(
        draw,
        [[point.views, point.visitors or 0] for point in points],
        [point.date for point in points],
        bounds=bounds,
        colors=colors,
        scale=scale,
        min_column=MIN_PAIR_COLUMN,
    )
    if not frame.days:
        return []
    drawn = points[-frame.days :]
    for (column_left, column_right), point in zip(frame.columns, drawn, strict=True):
        views_width, inner_gap, visitors_width = pair_widths(column_right - column_left)
        draw_bar(
            draw,
            (
                column_left,
                bar_top(point.views, frame.upper, top, bottom),
                column_left + views_width - 1,
                bottom - 1,
            ),
            fill=colors.views,
            style="solid",
        )
        if visitors_width > 0:
            visitors_left = column_left + views_width + inner_gap
            draw_bar(
                draw,
                (
                    visitors_left,
                    bar_top(point.visitors or 0, frame.upper, top, bottom),
                    visitors_left + visitors_width - 1,
                    bottom - 1,
                ),
                fill=colors.visitors,
                style="striped",
            )
    return drawn


def views_bar_chart(
    draw: ImageDraw.ImageDraw,
    points: list[DayPoint],
    *,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
    scale: float,
) -> list[DayPoint]:
    """Draw daily views alone, for a source that counts no visitors."""

    days = _single_bars(
        draw,
        [point.views for point in points],
        [point.date for point in points],
        bounds=bounds,
        colors=colors,
        scale=scale,
    )
    return points[-days:] if days else []


def sales_bar_chart(
    draw: ImageDraw.ImageDraw,
    rows: list[DayOrders],
    *,
    currency: str,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
    scale: float,
) -> list[DayOrders]:
    """Draw daily sales in whole units of `currency`, as `grouped_bar_chart`
    draws views."""

    days = _single_bars(
        draw,
        [whole_units(row.sales) for row in rows],
        [row.date for row in rows],
        bounds=bounds,
        colors=colors,
        scale=scale,
        tick_prefix=currency_prefix(currency),
    )
    return rows[-days:] if days else []


def _single_bars(
    draw: ImageDraw.ImageDraw,
    values: list[int],
    dates: list[date],
    *,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
    scale: float,
    tick_prefix: str = "",
) -> int:
    """Draw one solid bar a day, and return how many days fit."""

    _left, top, _right, bottom = bounds
    frame = chart_frame(
        draw,
        [[value] for value in values],
        dates,
        bounds=bounds,
        colors=colors,
        scale=scale,
        min_column=MIN_SPARK_COLUMN,
        tick_prefix=tick_prefix,
    )
    drawn = values[-frame.days :] if frame.days else []
    for (column_left, column_right), value in zip(frame.columns, drawn, strict=True):
        # A pixel between days, or equal neighbours merge into one block.
        width = max(1, column_right - column_left - 1)
        draw_bar(
            draw,
            (
                column_left,
                bar_top(value, frame.upper, top, bottom),
                column_left + width - 1,
                bottom - 1,
            ),
            fill=colors.views,
            style="solid",
        )
    return frame.days


def draw_chart_legend(
    draw: ImageDraw.ImageDraw,
    right: int,
    y: int,
    *,
    colors: LayoutColors,
    font: ImageFont.FreeTypeFont,
    scale: float,
) -> int:
    """Name the solid and the striped bars, ending at `right`, and return the
    legend's left edge."""

    height = font_height(font)
    swatch = max(6, round(height * 0.8))
    pad = max(3, round(4 * scale))
    spacing = pad * 3
    entries = (
        ("VIEWS", colors.views, "solid"),
        ("VISITORS", colors.visitors, "striped"),
    )
    widths = [swatch + pad + text_width(draw, label, font) for label, _, _ in entries]
    legend_left = right - (sum(widths) + spacing * (len(entries) - 1))
    x = legend_left
    swatch_top = y + max(0, (height - swatch) // 2)
    for (label, color, style), width in zip(entries, widths, strict=True):
        draw_bar(
            draw,
            (x, swatch_top, x + swatch, swatch_top + swatch),
            fill=color,
            style=style,
        )
        draw.text((x + swatch + pad, y), label, fill=colors.muted, font=font)
        x += width + spacing
    return legend_left


def bar_sparkline(
    draw: ImageDraw.ImageDraw,
    values: list[int],
    *,
    bounds: tuple[int, int, int, int],
    colors: LayoutColors,
) -> int:
    """Draw one daily series as bars, the latest day marked, and return how
    many days it drew.

    Bars rather than a line: on one bit a line loses its anti-aliasing and
    steps its diagonals, and a bar keeps each day countable.
    """

    left, top, right, bottom = bounds
    if not values:
        draw.text((left, top), "NO DATA", fill=colors.muted, font=load_font("bold", 9))
        return 0

    values = visible_days(values, right - left, MIN_SPARK_COLUMN)
    upper = chart_ceiling(values)
    columns = bar_columns(left, right, len(values))
    last = len(values) - 1
    draw.line((left, bottom, right, bottom), fill=colors.views, width=1)
    for index, ((bar_left, bar_right), value) in enumerate(
        zip(columns, values, strict=True)
    ):
        gap = 1 if bar_right - bar_left >= 3 else 0
        bar_right = max(bar_left, bar_right - gap - 1)
        top_y = bar_top(value, upper, top, bottom)
        if top_y >= bottom:
            continue
        draw.rectangle((bar_left, top_y, bar_right, bottom - 1), fill=colors.views)
        if index == last:
            # Inside the bar: an accent above it, in the series' own ink on
            # mono, would read as extra height.
            draw.rectangle(
                (bar_left, top_y, bar_right, min(bottom - 1, top_y + 1)),
                fill=colors.latest,
            )
    return len(values)


def draw_bar(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    *,
    fill: tuple[int, int, int],
    style: str,
) -> None:
    """Draw one bar, solid or striped.

    Stripes tell visitors from views on one bit, where both share an ink. The
    top row is always inked, so the height is exact; the other stripes are
    phased from the bottom edge, so bars on one baseline share rows.
    """

    left, top, right, bottom = box
    if bottom < top or right < left:
        return
    if style == "solid":
        draw.rectangle((left, top, right, bottom), fill=fill)
        return
    draw.line((left, top, right, top), fill=fill, width=1)
    for y in range(bottom, top, -2):
        draw.line((left, y, right, y), fill=fill, width=1)


def bar_columns(left: int, right: int, count: int) -> list[tuple[int, int]]:
    """Abutting x-spans for `count` columns, at least one pixel each."""

    span = max(1, right - left)
    columns: list[tuple[int, int]] = []
    for index in range(count):
        start = min(left + round(index * span / count), right - 1)
        end = min(max(left + round((index + 1) * span / count), start + 1), right)
        columns.append((start, end))
    return columns


def visible_days(points: list[_Day], plot_width: int, min_column: int) -> list[_Day]:
    """The most recent days that fit at `min_column` pixels each.

    More days than columns would draw neighbours over one another; a shorter
    window, which the caller captions, tells the truth.
    """

    return points[-max(1, plot_width // min_column) :]


def pair_widths(span: int) -> tuple[int, int, int]:
    """Split a column into views width, inner gap, and visitors width, never
    wider than the column."""

    span = max(1, span)
    column_gap = 1 if span >= 4 else 0
    inner_gap = 1 if span >= MIN_PAIR_COLUMN else 0
    usable = max(1, span - column_gap - inner_gap)
    views = max(1, (usable + 1) // 2)
    visitors = max(1, usable - views)
    if views + inner_gap + visitors > span:
        visitors = span - views - inner_gap
    return (views, inner_gap, max(0, visitors))


def bar_top(value: int, upper: float, top: int, bottom: int) -> int:
    """The y of a bar's top edge on an axis from zero at `bottom` to `upper`."""

    y = round(bottom - value / upper * (bottom - top))
    if value > 0:
        # A day that happened always draws at least one pixel.
        y = min(y, bottom - 1)
    return y


def chart_ceiling(values: list[int]) -> float:
    """The top of an axis that starts at zero, because counts are magnitudes:
    two nice steps, so the tallest bar sits near the top of the plot."""

    maximum = max(values)
    if maximum > MAX_PLOTTABLE_COUNT:
        raise ValueError(
            f"Count {maximum} is too large to plot truthfully; "
            f"the renderer supports up to {MAX_PLOTTABLE_COUNT}."
        )
    if maximum <= 0:
        return 1.0
    step = _nice_step(maximum / 2)
    return float(step * ceil(maximum / step))


def _nice_step(value: float) -> float:
    """Round up to a readable axis step, never below one whole count."""

    if value <= 1:
        return 1.0
    magnitude = 10.0 ** floor(log10(value))
    fraction = value / magnitude
    for candidate in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8):
        if fraction <= candidate:
            return candidate * magnitude
    return 10 * magnitude


def chart_ticks(upper: float) -> tuple[float, ...]:
    """Ticks from `upper` to zero, with the midpoint only if it is a whole
    count."""

    midpoint = upper / 2
    if upper < 2 or not midpoint.is_integer():
        return (upper, 0.0)
    return (upper, midpoint, 0.0)


def _format_axis(value: float) -> str:
    for divisor, suffix in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if value >= divisor:
            scaled = value / divisor
            if scaled < 10 and not scaled.is_integer():
                return f"{scaled:.1f}{suffix}"
            return f"{scaled:g}{suffix}"
    return f"{value:g}"
