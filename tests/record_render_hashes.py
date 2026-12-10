"""Record the render reference table and the preview images the README shows.

`tests/test_render.py` checks the same `render_frames`, so the hashes and the
previews never drift. Run after an intended visual change:

    uv run python tests/record_render_hashes.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path

from PIL import Image

from sop.models import snapshot_from_public_json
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
)


def render_frames() -> Iterator[tuple[str, str, Image.Image]]:
    """Yield (view, profile, image) for every view and profile, rendered at the
    snapshot's own `fetched_at` so no frame depends on the clock."""

    snapshot = snapshot_from_public_json(
        json.loads((FIXTURES / "sample-stats.json").read_text(encoding="utf-8"))
    )
    for view in VIEWS:
        for name, profile in PROFILES.items():
            yield (
                view,
                name,
                render(snapshot, profile, view=view, now=snapshot.fetched_at),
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
    for view, name, image in render_frames():
        table[f"{view}/{name}"] = frame_key(image)
        if (view, name) in PREVIEW_FRAMES:
            PREVIEWS.mkdir(parents=True, exist_ok=True)
            stem = name if view == "stats" else f"{view}-{name}"
            image.save(PREVIEWS / f"{stem}.png", format="PNG")
    TABLE_PATH.write_text(json.dumps(table, indent=2) + "\n", encoding="utf-8")
    print(f"{TABLE_PATH}: {len(table)} frames")


if __name__ == "__main__":
    main()
