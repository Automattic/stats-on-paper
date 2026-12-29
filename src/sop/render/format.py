"""Numbers, labels, and identity strings as a panel writes them."""

from __future__ import annotations

from datetime import date
from math import floor
from typing import Literal
from urllib.parse import urlsplit

from sop.models import SiteRef, StatsSnapshot, zone_label

AGED_AFTER_SECONDS = 2 * 60 * 60


def provider(source: str) -> Literal["jetpack", "parsely"] | None:
    """The stats provider a snapshot's `source` names, if it is one we brand."""

    normalized = source.lower()
    if normalized in {"wpcom", "jetpack", "wordpress.com"}:
        return "jetpack"
    if normalized in {"parsely", "parse.ly"}:
        return "parsely"
    return None


def source_label(source: str) -> str:
    name = {"jetpack": "Jetpack Stats", "parsely": "Parse.ly"}.get(
        provider(source) or ""
    )
    if name is not None:
        return name
    return source if len(source) <= 18 else f"{source[:17]}…"


def compact_count(value: int) -> str:
    if abs(value) < 1_000:
        return f"{value:,}"
    # Smallest unit first, so 999,500 moves up to 1m rather than read 1000k.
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


def whole_minutes(minutes: float | None) -> int | str:
    """Engaged minutes, where a few seconds are not yet nothing."""

    if minutes is None:
        return "—"
    return "<1" if 0 < minutes < 1 else whole_units(minutes)


def time_per_view(minutes: float | None, views: int) -> str:
    """Engaged time per view, in minutes and seconds: 1:15."""

    if minutes is None or views <= 0:
        return "—"
    minute, second = divmod(round(minutes * 60 / views), 60)
    return f"{minute}:{second:02d}"


def safe_percent(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator:.1%}"


# Every other currency is written by its code, so "$" only ever means US
# dollars and "¥" only yen.
CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}


def currency_prefix(currency: str) -> str:
    """What an amount is written after: $546, €546, CHF 546."""

    return CURRENCY_SYMBOLS.get(currency, f"{currency} ")


def whole_units(amount: float) -> int:
    """Half a unit rounds up, as on a receipt, not to the even neighbour."""

    return floor(amount + 0.5)


def trend_period_label(days: int, *, compact: bool) -> str:
    if not days:
        return "NO TREND" if compact else "TREND"
    unit = "DAY" if days == 1 else "DAYS"
    return f"{days} {unit}" if compact else f"LAST {days} {unit}"


def day_label(day: date) -> str:
    return f"{day.day} {day:%b}"


def updated_label(snapshot: StatsSnapshot, *, delayed: bool, compact: bool) -> str:
    """The fetch time on the site's clock, with its date: e-ink keeps the last
    frame when the schedule stops, so a bare time or a relative age would
    still look current days later."""

    fetched = snapshot.site_fetched_at
    zone = zone_label(snapshot.utc_offset)
    if compact:
        time = f"{day_label(fetched)} {fetched:%H:%M}"
        return time if delayed else f"{time} {zone}"
    lead = "Refresh delayed ·" if delayed else "Updated"
    return f"{lead} {fetched:%H:%M} {zone} · {day_label(fetched)}"


def site_domain(site: SiteRef) -> str:
    """The site's domain, or its name when the URL has none."""

    url = site.url
    parsed = urlsplit(url if "://" in url else f"//{url}")
    domain = parsed.hostname or parsed.path.split("/", 1)[0]
    domain = domain.removeprefix("www.").rstrip(".") or site.name
    try:
        return domain.encode("ascii").decode("idna")
    except UnicodeError:
        return domain
