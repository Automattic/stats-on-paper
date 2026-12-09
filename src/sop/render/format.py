"""Human-readable numbers, labels and identity strings."""

from __future__ import annotations

from collections.abc import Sized
from datetime import date, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from sop.models import StatsSnapshot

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
    for divisor, suffix in (
        (1_000_000_000, "b"),
        (1_000_000, "m"),
        (1_000, "k"),
    ):
        if abs(value) >= divisor:
            scaled = value / divisor
            precision = 1 if abs(scaled) < 100 else 0
            formatted = f"{scaled:.{precision}f}"
            if "." in formatted:
                formatted = formatted.rstrip("0").rstrip(".")
            return formatted + suffix
    return f"{value:,}"


def safe_ratio(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator:.1f}×"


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
    timestamp = snapshot.fetched_at.astimezone(timezone(snapshot.utc_offset))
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


def zone_label(offset: timedelta) -> str:
    """A UTC offset as people write it: UTC, UTC+10, UTC+5:45, UTC-3."""

    if not offset:
        return "UTC"
    hours, minutes = divmod(abs(offset) // timedelta(minutes=1), 60)
    sign = "-" if offset < timedelta(0) else "+"
    return f"UTC{sign}{hours}" + (f":{minutes:02d}" if minutes else "")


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
