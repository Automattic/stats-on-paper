"""Record the render reference table and the preview images the README shows.

`tests/test_render.py` checks the same `render_frames`, so the hashes and the
previews never drift. Run after an intended visual change:

    uv run python tests/record_render_hashes.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from PIL import Image

from sop.models import (
    PERIODS,
    StatsSnapshot,
    TopPost,
    Totals,
    snapshot_from_public_json,
)
from sop.render import render
from sop.render.layout import VIEWS
from sop.render.palette import PROFILES

FIXTURES = Path(__file__).parent / "fixtures"
TABLE_PATH = FIXTURES / "render-hashes.json"
PREVIEWS = Path(__file__).parents[1] / "assets" / "previews"
PREVIEW_FRAMES = (
    ("stats", "impression-7in3"),
    ("stats", "trmnl"),
    ("stats", "trmnl-bwry"),
    ("stats", "waveshare-2in13"),
    ("commerce", "impression-7in3"),
    ("parsely", "impression-7in3"),
    ("parsely", "trmnl-bwry"),
    ("posts", "impression-7in3"),
    ("posts", "trmnl-bwry"),
    ("stats-7-days", "impression-7in3"),
)


def render_frames() -> Iterator[tuple[str, str, Image.Image]]:
    """Yield (screen, profile, image) for every view, for the traffic as
    Parse.ly has it, and for a longer period, on every profile, rendered at the
    snapshot's own `fetched_at` so no frame depends on the clock."""

    snapshot = snapshot_from_public_json(
        json.loads((FIXTURES / "sample-stats.json").read_text(encoding="utf-8"))
    )
    parsely = from_parsely(snapshot)
    screens = {
        view: (parsely if view == "posts" else snapshot, view, "today")
        for view in VIEWS
    }
    screens["parsely"] = (parsely, "stats", "today")
    screens["stats-7-days"] = (snapshot, "stats", "7-days")
    screens["posts-7-days"] = (parsely, "posts", "7-days")
    for screen, (drawn, view, period) in screens.items():
        for name, profile in PROFILES.items():
            image = render(
                drawn, profile, view=view, period=period, now=drawn.fetched_at
            )
            yield screen, name, image


def from_parsely(snapshot: StatsSnapshot) -> StatsSnapshot:
    """The same traffic as Parse.ly would report it."""

    today = Totals(snapshot.today.views, None, None, None, engaged_minutes=2311)
    yesterday = Totals(snapshot.yesterday.views, None, None, None, engaged_minutes=2064)
    return replace(
        snapshot,
        source="parsely",
        commerce=None,
        today=today,
        yesterday=yesterday,
        series=[
            replace(point, visitors=None, engaged_minutes=point.views * 1.25)
            for point in snapshot.series
        ],
        # A longer period has the same posts, each with more views.
        posts={
            period: [
                TopPost("Harbour tunnel opens after nine years of delays", 412 * days),
                TopPost("What the new school timetable means for parents", 287 * days),
                TopPost("Live: council votes on the night bus budget", 251 * days),
                TopPost("The bakery that feeds half the old town", 164 * days),
                TopPost("Storm warning extended to Thursday morning", 98 * days),
            ]
            for period, days in PERIODS.items()
        },
    )


def frame_key(image: Image.Image) -> dict[str, object]:
    """The bytes sent to the panel and the inks they mean. A P-mode frame's
    bytes are palette indices, so neither half alone notices a recoloured or
    a reordered palette."""

    palette = image.getpalette() or []
    return {
        "mode": image.mode,
        "size": list(image.size),
        "sha256": sha256(image.tobytes() + bytes(palette)).hexdigest(),
    }


def main() -> None:
    table: dict[str, dict[str, object]] = {}
    for screen, name, image in render_frames():
        table[f"{screen}/{name}"] = frame_key(image)
        if (screen, name) in PREVIEW_FRAMES:
            PREVIEWS.mkdir(parents=True, exist_ok=True)
            stem = name if screen == "stats" else f"{screen}-{name}"
            image.save(PREVIEWS / f"{stem}.png", format="PNG")
    TABLE_PATH.write_text(json.dumps(table, indent=2) + "\n", encoding="utf-8")
    print(f"{TABLE_PATH}: {len(table)} frames")


if __name__ == "__main__":
    main()
