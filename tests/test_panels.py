"""The panel adapters, run against stand-ins for the vendor drivers, which
only work on a Raspberry Pi."""

from __future__ import annotations

import sys
from collections.abc import Callable
from types import ModuleType, SimpleNamespace

import pytest

from sop.panels.waveshare import Waveshare4in26


def _waveshare(monkeypatch: pytest.MonkeyPatch, sleep: Callable[[], None]) -> list[str]:
    """Install a stand-in for Waveshare's `waveshare_epd` package and return
    the calls it sees, in order."""
    calls: list[str] = []

    class EPD:
        def sleep(self) -> None:
            calls.append("sleep")
            sleep()

    epdconfig = SimpleNamespace(module_exit=lambda: calls.append("module_exit"))
    epd4in26 = ModuleType("waveshare_epd.epd4in26")
    vars(epd4in26).update(EPD=EPD, epdconfig=epdconfig)
    package = ModuleType("waveshare_epd")
    vars(package).update(epd4in26=epd4in26)
    monkeypatch.setitem(sys.modules, "waveshare_epd", package)
    monkeypatch.setitem(sys.modules, "waveshare_epd.epd4in26", epd4in26)
    return calls


def test_a_waveshare_panel_that_sleeps_keeps_the_drivers_own_power_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Waveshare's sleep() sends the deep-sleep command and then switches the
    power off itself."""
    calls = _waveshare(monkeypatch, lambda: None)

    Waveshare4in26().sleep()

    assert calls == ["sleep"]


@pytest.mark.parametrize("failure", [OSError("SPI write failed"), KeyboardInterrupt()])
def test_a_waveshare_panel_that_cannot_sleep_has_its_power_switched_off(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """Waveshare's sleep() switches the power off only after the deep-sleep
    command goes out over SPI, so a closed SPI bus or Ctrl+C during its
    two-second wait would leave the panel powered."""

    def fails() -> None:
        raise failure

    calls = _waveshare(monkeypatch, fails)

    with pytest.raises(type(failure)):
        Waveshare4in26().sleep()

    assert calls == ["sleep", "module_exit"]
