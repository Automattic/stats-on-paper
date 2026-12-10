"""Turn the RGB working canvas into what a panel can physically show."""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from sop.render.palette import PanelProfile


def quantize(image: Image.Image, profile: PanelProfile) -> Image.Image:
    """Snap each pixel to the nearest palette colour, without dithering or
    repair: on sparse palettes the layout draws no blended edges, so the
    nearest colour is always the one it meant."""

    if profile.output_mode == "1":
        return image.convert("1", dither=Image.Dither.NONE)

    palette = Image.new("P", (1, 1))
    flat = [channel for color in profile.colors for channel in color]
    palette.putpalette(flat + [0] * (768 - len(flat)))
    return image.quantize(palette=palette, dither=Image.Dither.NONE)


def encode_png(image: Image.Image, profile: PanelProfile) -> bytes:
    """Write a palette frame at the fewest bits its profile needs, not
    Pillow's 8: TRMNL sends its OG family 1- and 2-bit PNGs, as their
    firmware cannot decode full-colour rows that wide. The depth follows the
    profile, never the picture."""

    output = BytesIO()
    if profile.output_mode == "P":
        bits = next(depth for depth in (1, 2, 4, 8) if len(profile.colors) <= 2**depth)
        image.save(output, format="PNG", bits=bits)
    else:
        image.save(output, format="PNG")
    return output.getvalue()


def pixel_values(image: Image.Image) -> tuple[object, ...]:
    """Read pixels on Pillow 11 and the renamed Pillow 12.1+ API."""

    modern = getattr(image, "get_flattened_data", None)
    if callable(modern):
        return tuple(modern())
    return tuple(image.getdata())
