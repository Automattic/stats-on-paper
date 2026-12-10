"""Rendering for TRMNL models and uploading to a Webhook Image plugin."""

from __future__ import annotations

import io

import pytest
import requests
import responses
from PIL import Image

from sop.models import StatsSnapshot
from sop.render import render
from sop.render.output import encode_png, pixel_values, quantize
from sop.render.palette import PROFILES
from sop.trmnl import TRMNL_PANELS, PushError, push_png, wait_for_network

WEBHOOK = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"

# Each model's screen, the largest upload TRMNL accepts for it
# (https://trmnl.com/api/models), and the PNG bit depth and colour type its
# firmware's decoder takes.
TRMNL_SCREENS = {
    "trmnl": ((800, 480), 90_000, (1, 0)),
    "trmnl-bwry": ((800, 480), 90_000, (2, 3)),
    "trmnl-x": ((1872, 1404), 750_000, (4, 3)),
}


def bwry_ink(red: int, green: int, blue: int) -> str:
    """The colour reduction in TRMNL's B/W/R/Y firmware (GetBWYRPixel), as
    the firmware's simulator in usetrmnl/trmnl-firmware mirrors it. Restated
    from that GPL-3.0 project's src/color_reduce.cpp, so the tests can see
    each ink as the device does."""
    gray = (blue + red + green * 2) >> 2
    if red > blue or green > blue:
        if gray < 90 and red < 80 and green < 80:
            return "black"
        if red - blue > 32 and red - green > red / 2:
            return "red"
        if red - blue > 32 and green - blue > 32:
            return "yellow"
        return "white"
    return "white" if gray >= 100 else "black"


def test_every_trmnl_model_gets_a_frame_it_can_show(snapshot: StatsSnapshot) -> None:
    """TRMNL passes an upload on untouched; even an all-white frame keeps the depth."""
    assert set(TRMNL_PANELS) == set(TRMNL_SCREENS)

    for name, (size, limit, header) in TRMNL_SCREENS.items():
        profile = PROFILES[name]
        image = render(snapshot, profile, now=snapshot.fetched_at)
        blank = quantize(Image.new("RGB", profile.size, (255, 255, 255)), profile)
        assert image.size == size, name

        for frame in (image, blank):
            png = encode_png(frame, profile)
            assert len(png) < limit, (name, len(png))
            assert (png[24], png[25]) == header, name
            decoded = Image.open(io.BytesIO(png)).convert("RGB")
            assert pixel_values(decoded) == pixel_values(frame.convert("RGB"))


def test_bwry_inks_survive_the_firmware_colour_reduction(
    snapshot: StatsSnapshot,
) -> None:
    """The B/W/R/Y OG maps each pixel's RGB by its own rule, not palette indices."""
    meant = {
        (255, 255, 255): "white",
        (0, 0, 0): "black",
        (220, 38, 38): "red",
        (245, 196, 0): "yellow",
    }
    assert set(PROFILES["trmnl-bwry"].colors) == set(meant)
    for color, ink in meant.items():
        assert bwry_ink(*color) == ink, color

    image = render(snapshot, PROFILES["trmnl-bwry"], now=snapshot.fetched_at)
    used = set(pixel_values(image.convert("RGB")))
    assert {"black", "white", "yellow"} <= {bwry_ink(*color) for color in used}


@responses.activate
def test_only_trmnls_acknowledgement_counts_as_delivered() -> None:
    """No redirect is followed, nor TRMNL's text repeated: it may quote the URL."""
    png = b"\x89PNG\r\n\x1a\nnot really"
    responses.post(WEBHOOK, json={"data": {"message": "ok"}})
    push_png(png, WEBHOOK)
    request = responses.calls[0].request
    assert request.headers["Content-Type"] == "image/png"
    assert request.headers["User-Agent"].startswith("stats-on-paper/")
    assert request.body == png

    for status, headers, body, hint in (
        (302, {"Location": "https://trmnl.com/login"}, "{}", "Webhook URL"),
        (307, {"Location": "https://elsewhere.test/up"}, "{}", "Webhook URL"),
        (200, {}, '{"error": "rejected"}', "did not accept"),
        (200, {}, "<html>Down for maintenance</html>", "may not have arrived"),
        (200, {}, '{"ok": true}', "may not have arrived"),
        (401, {}, "{}", "Webhook URL"),
        (403, {}, "{}", "refused"),
        (404, {}, "{}", "Webhook URL"),
        (422, {}, f'{{"error": "bad image for {WEBHOOK}"}}', "too large"),
        (429, {}, "{}", "12 times an hour"),
        (503, {}, "{}", "may not have arrived"),
    ):
        responses.reset()
        responses.post(WEBHOOK, status=status, headers=headers, body=body)

        with pytest.raises(PushError) as caught:
            push_png(png, WEBHOOK)

        message = str(caught.value)
        assert str(status) in message
        assert hint in message
        assert "0123abcd" not in message
        assert "maintenance" not in message
        assert len(responses.calls) == 1, "nothing was followed"


@pytest.mark.parametrize(
    ("error", "hint"),
    [
        (
            requests.ConnectionError("Max retries exceeded with url: /0123abcd-test"),
            "next push will try again",
        ),
        (requests.exceptions.InvalidURL("bad /0123abcd-test"), "Copy the whole"),
    ],
)
@responses.activate
def test_a_failed_request_keeps_the_url_out_of_every_trace(
    error: Exception, hint: str
) -> None:
    """requests names the URL it failed on; no message or chained error keeps it."""
    responses.post(WEBHOOK, body=error)

    with pytest.raises(PushError) as caught:
        push_png(b"png", WEBHOOK)

    assert hint in str(caught.value)
    assert "0123abcd" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


class FakeNetwork:
    """A network that comes up after a number of tries, on a fake clock."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.now = 0.0
        self.addresses: list[tuple[str, int]] = []

    def connect(self, address: tuple[str, int], timeout: float) -> io.BytesIO:
        self.addresses.append(address)
        if self.failures:
            self.failures -= 1
            self.now += timeout
            raise OSError("Network is unreachable")
        return io.BytesIO()

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


def test_a_push_waits_up_to_two_minutes_for_the_network() -> None:
    """A Mac runs a missed push the moment it wakes, before Wi-Fi is back."""
    waking = FakeNetwork(failures=3)
    assert wait_for_network(
        WEBHOOK, connect=waking.connect, sleep=waking.sleep, clock=waking.clock
    )
    assert waking.addresses == [("trmnl.com", 443)] * 4

    offline = FakeNetwork(failures=1_000)
    assert not wait_for_network(
        WEBHOOK, connect=offline.connect, sleep=offline.sleep, clock=offline.clock
    )
    assert 120 <= offline.now < 140
