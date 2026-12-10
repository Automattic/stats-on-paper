"""Pimoroni Inky Impression driver."""

from __future__ import annotations

from typing import Any

from PIL import Image


class InkyImpression:
    def __init__(self) -> None:
        try:
            from inky.auto import auto  # type: ignore[import-not-found]
        except ImportError as error:
            raise RuntimeError(
                "The Inky driver is not installed. Run `uv sync --extra inky` "
                "in the checkout."
            ) from error
        self._display: Any = auto()

    def show(self, image: Image.Image) -> None:
        self._display.set_image(image)
        self._display.show()

    def sleep(self) -> None:
        # Inky has no sleep call: show() leaves the panel holding the frame.
        return None
