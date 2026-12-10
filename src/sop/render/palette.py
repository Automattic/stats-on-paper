"""Native-size render targets, their physical palettes, and the layout's inks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from sop.render.format import provider

# The colours the layout asks for; quantization snaps them to a panel's own.
BACKGROUND = (255, 255, 255)
INK = (17, 17, 17)
BLACK = (0, 0, 0)
MUTED = (84, 84, 84)
BLUE = (35, 82, 170)
RED = (220, 38, 38)
YELLOW = (245, 196, 0)
JETPACK_GREEN = (6, 158, 8)
PARSELY_GREEN = (89, 170, 71)

PaletteKind = Literal["mono", "four-color", "spectra", "grayscale"]

MONO = ((255, 255, 255), (0, 0, 0))
FOUR_COLOR = ((255, 255, 255), (0, 0, 0), RED, YELLOW)
SPECTRA_6 = ((0, 0, 0), (255, 255, 255), RED, YELLOW, BLUE, (48, 135, 74))


@dataclass(frozen=True)
class PanelProfile:
    name: str
    size: tuple[int, int]
    colors: tuple[tuple[int, int, int], ...]
    output_mode: Literal["1", "P"]

    @property
    def kind(self) -> PaletteKind:
        """Which ink policy and quantization path this panel needs."""

        if self.output_mode == "1":
            return "mono"
        palette = set(self.colors)
        if RED in palette and YELLOW in palette and len(palette) == 4:
            return "four-color"
        if BLUE in palette:
            return "spectra"
        return "grayscale"


PROFILES: dict[str, PanelProfile] = {
    profile.name: profile
    for profile in (
        PanelProfile("waveshare-2in13", (250, 122), MONO, "1"),
        PanelProfile("waveshare-2in13-four-color", (250, 122), FOUR_COLOR, "P"),
        PanelProfile("impression-4in0", (600, 400), SPECTRA_6, "P"),
        PanelProfile("waveshare-4in26", (800, 480), MONO, "1"),
        PanelProfile("waveshare-4in26-four-color", (800, 480), FOUR_COLOR, "P"),
        PanelProfile("impression-7in3", (800, 480), SPECTRA_6, "P"),
        PanelProfile(
            "waveshare-10in3",
            (1872, 1404),
            ((0, 0, 0), (85, 85, 85), (170, 170, 170), (255, 255, 255)),
            "P",
        ),
        PanelProfile("trmnl", (800, 480), MONO, "1"),
        # The four-colour OG's firmware maps each pixel to an ink itself, and
        # these four land on white, black, red, and yellow there.
        PanelProfile("trmnl-bwry", (800, 480), FOUR_COLOR, "P"),
        # Sixteen greys, so anti-aliased text keeps its smooth edges.
        PanelProfile(
            "trmnl-x",
            (1872, 1404),
            tuple((level, level, level) for level in range(0, 256, 17)),
            "P",
        ),
    )
}


def get_profile(name: str) -> PanelProfile:
    try:
        return PROFILES[name]
    except KeyError as error:
        choices = ", ".join(PROFILES)
        raise ValueError(f"Unknown panel {name!r}. Choose one of: {choices}") from error


@dataclass(frozen=True, kw_only=True)
class LayoutColors:
    """The inks one render uses, chosen once per panel kind and provider."""

    ink: tuple[int, int, int]
    muted: tuple[int, int, int]
    views: tuple[int, int, int]
    visitors: tuple[int, int, int]
    latest: tuple[int, int, int]
    brand: tuple[int, int, int]
    footer_rule: tuple[int, int, int]
    divider: tuple[int, int, int]
    alert: tuple[int, int, int]


def layout_colors(profile: PanelProfile, source: str) -> LayoutColors:
    if profile.kind == "grayscale":
        # True black: sixteen greys have an exact match for INK one step
        # above black, and every stroke would land there.
        return LayoutColors(
            ink=BLACK,
            muted=MUTED,
            views=BLACK,
            visitors=MUTED,
            latest=BLACK,
            brand=BLACK,
            footer_rule=BLACK,
            divider=(168, 164, 153),
            alert=BLACK,
        )
    mono = LayoutColors(
        ink=INK,
        muted=INK,
        views=INK,
        visitors=INK,
        latest=INK,
        brand=INK,
        footer_rule=INK,
        divider=INK,
        alert=INK,
    )
    if profile.kind == "mono":
        return mono
    if profile.kind == "four-color":
        # Yellow for structure; red only warns of a delayed refresh.
        return replace(mono, latest=YELLOW, footer_rule=YELLOW, alert=RED)
    branded = provider(source)
    green = PARSELY_GREEN if branded == "parsely" else JETPACK_GREEN
    brand = green if branded else INK
    return replace(
        mono,
        views=brand,
        visitors=BLUE,
        latest=brand,
        brand=brand,
        footer_rule=brand,
        alert=RED,
    )
