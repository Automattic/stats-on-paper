"""Human-readable numbers, labels and identity strings."""

from __future__ import annotations

from collections.abc import Iterable, Sized
from datetime import date
from decimal import Decimal
from math import floor
from typing import Literal
from urllib.parse import urlsplit

from sop.models import StatsSnapshot, zone_label

AGED_AFTER_SECONDS = 2 * 60 * 60


def provider(source: str) -> Literal["jetpack", "parsely"] | None:
    """The stats provider a snapshot's `source` names, if it is one we brand."""

    normalized = source.lower()
    if normalized in {"wpcom", "jetpack", "wordpress.com"}:
        return "jetpack"
    if normalized in {"parsely", "parse.ly"}:
        return "parsely"
    return None


def compact_count(value: int) -> str:
    if abs(value) < 1_000:
        return f"{value:,}"
    # From the smallest unit up, so a figure that rounds to 1000 of one unit,
    # such as 999,500, is written in the next: 1m, not 1000k.
    for divisor, suffix in (
        (1_000, "k"),
        (1_000_000, "m"),
        (1_000_000_000, "b"),
    ):
        scaled = value / divisor
        precision = 1 if abs(scaled) < 100 else 0
        formatted = f"{scaled:.{precision}f}"
        if abs(float(formatted)) < 1_000 or suffix == "b":
            break
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted + suffix


def safe_ratio(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator:.1f}×"


def safe_percent(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator:.1%}"


# Symbols for the currencies most stores sell in. Every other currency is
# written by its code, those sharing one of these symbols included, so on a
# frame "$" only ever means US dollars and "¥" only yen.
CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}


def currency_prefix(currency: str) -> str:
    """What an amount in `currency` is written after: $546, €546, CHF 546."""

    return CURRENCY_SYMBOLS.get(currency, f"{currency} ")


def total_amount(amounts: Iterable[float]) -> float:
    """Amounts added as the decimals they were written as: ten of 0.15 come
    to 1.5, where adding the floats gives 1.4999999999999998, which
    `whole_units` would round down."""

    return float(sum((Decimal(repr(amount)) for amount in amounts), Decimal(0)))


def whole_units(amount: float) -> int:
    """An amount in whole currency units, half a unit rounding up as on a
    receipt rather than to the even neighbour, as `round` would."""

    return floor(amount + 0.5)


def trend_period_label(points: Sized, *, compact: bool) -> str:
    if not points:
        return "NO TREND" if compact else "TREND"
    # Count the days drawn, not the calendar span: a series with gaps is drawn
    # one bar per point, and the caption must agree with the rail's DAYS SHOWN.
    days = len(points)
    unit = "DAY" if days == 1 else "DAYS"
    return f"{days} {unit}" if compact else f"LAST {days} {unit}"


def day_label(day: date) -> str:
    """A day as the panel names it, such as 27 JUL."""

    return f"{day.day} {day:%b}".upper()


def updated_label(snapshot: StatsSnapshot, age_seconds: int, *, compact: bool) -> str:
    # The site's clock, which counts the day the numbers cover.
    timestamp = snapshot.site_fetched_at
    zone = zone_label(snapshot.utc_offset)
    if age_seconds > AGED_AFTER_SECONDS:
        # The fetch time, not a relative age: a TRMNL keeps showing the last
        # picture it received, and "3 hr old" would still say so days later.
        # The layout draws this label in its alert ink, bold on compact panels.
        if compact:
            return f"{timestamp.day} {timestamp:%b %H:%M}"
        return (
            f"Refresh delayed · {timestamp:%H:%M} {zone} · "
            f"{timestamp.day} {timestamp:%b}"
        )
    if compact:
        # Dated like the delayed label: e-ink keeps the last frame when the
        # schedule stops, and a bare time would look like today's for days.
        return f"{timestamp.day} {timestamp:%b %H:%M} {zone}"
    return f"Updated {timestamp:%H:%M} {zone} · {timestamp.day} {timestamp:%b}"


def site_domain(url: str, *, fallback: str = "") -> str:
    parsed = urlsplit(url if "://" in url else f"//{url}")
    domain = parsed.hostname or parsed.path.split("/", 1)[0]
    domain = domain.removeprefix("www.").rstrip(".") or fallback
    try:
        return domain.encode("ascii").decode("idna")
    except (UnicodeError, UnicodeDecodeError):
        return domain


def truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else f"{value[: limit - 1]}…"
