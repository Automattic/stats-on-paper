"""Bundled fonts and provider marks, from the wheel or the checkout."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import cast

from PIL import Image, ImageFont

from sop.render.format import provider
from sop.render.output import pixel_values


def _asset_path(kind: str, filename: str) -> Path:
    packaged = files("sop").joinpath("assets", kind, filename)
    if packaged.is_file():
        return Path(str(packaged))
    repository = Path(__file__).resolve().parents[3] / "assets" / kind / filename
    if repository.is_file():
        return repository
    raise RuntimeError(
        f"Bundled asset {filename} is missing; reinstall stats-on-paper."
    )


@lru_cache(maxsize=256)
def load_font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    """Cached generously: fitting text probes many sizes per figure, and one
    `serve` process renders every panel."""

    filename = "Inter-Bold.otf" if weight == "bold" else "Inter-Regular.otf"
    # The basic engine, not libraqm, which only some Pillow wheels bundle: it
    # keeps a frame byte-identical on every platform.
    return ImageFont.truetype(
        str(_asset_path("fonts", filename)),
        size=size,
        layout_engine=ImageFont.Layout.BASIC,
    )


@lru_cache(maxsize=24)
def logo_image(
    source: str,
    *,
    height: int,
    color: tuple[int, int, int],
    crisp: bool,
) -> Image.Image | None:
    """The provider's mark at `height`, in `color`.

    With `crisp`, edge alpha is snapped to opaque or clear, so compositing
    never makes a blend the panel's palette cannot show.
    """

    branded = provider(source)
    if branded is None:
        return None
    with Image.open(_asset_path("logos", f"{branded}-mark.png")) as opened:
        raw = opened.convert("RGBA")
    target_width = max(1, round(raw.width * height / raw.height))
    resized = raw.resize((target_width, height), Image.Resampling.LANCZOS)
    recolored: list[tuple[int, int, int, int]] = []
    for red, green, blue, alpha in cast(
        tuple[tuple[int, int, int, int], ...], pixel_values(resized)
    ):
        if crisp:
            alpha = 255 if alpha >= 128 else 0
        if alpha == 0:
            recolored.append((0, 0, 0, 0))
        elif min(red, green, blue) > 215:
            recolored.append((255, 255, 255, alpha))
        else:
            recolored.append((*color, alpha))
    output = Image.new("RGBA", resized.size)
    output.putdata(recolored)
    return output
