from __future__ import annotations

import io
import logging
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import responses
from PIL import Image

import sop.cli
from sop.cache import SnapshotCache
from sop.cli import run
from sop.config import Config, ConfigError, load_config
from sop.models import StatsSnapshot
from sop.service import cache_key


def test_a_command_loads_configuration_once(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    loads = 0
    real_load_config = sop.cli.load_config

    def counting_load_config(*args: object, **kwargs: object) -> object:
        nonlocal loads
        loads += 1
        return real_load_config(*args, **kwargs)

    monkeypatch.setattr(sop.cli, "load_config", counting_load_config)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )

    assert run(["fetch"]) == 0
    assert loads == 1
    assert capsys.readouterr().out.startswith('{\n  "schema": 2,')


def test_url_source_does_not_demand_a_site(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.local")
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )

    assert run(["fetch"]) == 0


def test_flags_override_configuration_and_config_fills_the_rest(
    monkeypatch: pytest.MonkeyPatch, snapshot: object, tmp_path: Path
) -> None:
    """One rule covers all three cases: flag wins, config fills, absence fails."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )
    calls: list[tuple[str, str]] = []

    def recording_render(snap: object, profile: object, *, view: str) -> object:
        calls.append((profile.name, view))
        return Image.new("RGB", (4, 4))

    monkeypatch.setattr(sop.cli, "render", recording_render)
    output = str(tmp_path / "out.png")

    monkeypatch.setenv("SOP_VIEW", "stats")
    monkeypatch.setenv("SOP_PANEL", "trmnl")
    assert run(["render", "--view", "commerce", "-o", output]) == 0
    assert calls[-1] == ("trmnl", "commerce"), "flag beats SOP_VIEW, SOP_PANEL fills in"

    assert run(["render", "--panel", "waveshare-2in13", "-o", output]) == 0
    assert calls[-1] == ("waveshare-2in13", "stats"), "flag beats SOP_PANEL"

    monkeypatch.delenv("SOP_PANEL")
    with pytest.raises(ConfigError, match="Missing SOP_PANEL"):
        run(["render", "-o", output])


def test_the_screen_decides_what_is_fetched(
    monkeypatch: pytest.MonkeyPatch, snapshot: object, tmp_path: Path
) -> None:
    """--view commerce fetches the store's orders. Only a snapshot from another
    sop serve can lack them, and the error says where to set the screen."""
    from dataclasses import replace

    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.setenv("SOP_PANEL", "trmnl")
    built: list[Config] = []
    storeless = replace(snapshot, commerce=None)

    def build(config: Config) -> object:
        built.append(config)
        return SimpleNamespace(get_snapshot=lambda max_age: storeless)

    monkeypatch.setattr(sop.cli, "build_service", build)

    with pytest.raises(ConfigError, match="SOP_VIEW=commerce on the sop serve"):
        run(["render", "--view", "commerce", "-o", str(tmp_path / "o.png")])
    assert built[0].commerce


def test_push_checks_every_setting_before_reading_a_token(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    """A push that could not show correctly stops before any request, and the
    message names the setting. The webhook URL is never echoed."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_PANEL", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.delenv("SOP_TRMNL_WEBHOOK_URL", raising=False)
    builds = 0

    def counting_build(config: object) -> object:
        nonlocal builds
        builds += 1
        return SimpleNamespace(get_snapshot=lambda max_age: snapshot)

    monkeypatch.setattr(sop.cli, "build_service", counting_build)

    for name, value, message in (
        (None, None, "Missing SOP_TRMNL_WEBHOOK_URL"),
        ("SOP_TRMNL_WEBHOOK_URL", "http://trmnl.test/0123abcd", "https://"),
        ("SOP_TRMNL_WEBHOOK_URL", "HTTPS://trmnl.test/0123abcd", "Missing SOP_PANEL"),
        ("SOP_PANEL", "waveshare-4in26", "not a TRMNL model"),
        ("SOP_PANEL", "trmnl-x", None),
        ("SOP_VIEW", "comerce", "SOP_VIEW is 'comerce'"),
    ):
        if name is not None:
            monkeypatch.setenv(name, value)
        if message is None:
            continue
        with pytest.raises(ConfigError, match=message) as caught:
            run(["push"])
        assert "0123abcd" not in str(caught.value)
    assert builds == 0
    assert "--panel" in _push_error(monkeypatch, "SOP_PANEL", "waveshare-4in26")


def _push_error(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> str:
    monkeypatch.setenv(name, value)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    with pytest.raises(ConfigError) as caught:
        run(["push"])
    return str(caught.value)


def test_push_uploads_the_frame_for_the_trmnl_model(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: StatsSnapshot,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`sop push` renders the configured TRMNL model fresh and uploads it in
    that model's own PNG format, and dates the numbers on the site's clock,
    as the frame's footer does."""
    snapshot = replace(snapshot, utc_offset=timedelta(hours=2))
    webhook = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", webhook)
    monkeypatch.setenv("SOP_PANEL", "trmnl-x")
    ages: list[float] = []

    def get_snapshot(max_age: float) -> object:
        ages.append(max_age)
        return snapshot

    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=get_snapshot),
    )
    uploads: list[tuple[tuple[int, int], int, int, str]] = []

    def recording_push(png: bytes, url: str) -> None:
        size = Image.open(io.BytesIO(png)).size
        uploads.append((size, png[24], png[25], url))

    monkeypatch.setattr(sop.cli, "push_png", recording_push)

    assert run(["push"]) == 0, "SOP_PANEL picks the model"
    assert run(["push", "--panel", "trmnl-bwry"]) == 0, "the flag beats SOP_PANEL"
    assert run(["push", "--panel", "trmnl"]) == 0

    assert uploads == [
        ((1872, 1404), 4, 3, webhook),
        ((800, 480), 2, 3, webhook),
        ((800, 480), 1, 0, webhook),
    ]
    assert ages == [0, 0, 0], "a push always asks for the latest numbers"
    output = capsys.readouterr().out
    assert "trmnl-bwry" in output
    assert "numbers from 2026-07-27 14:34 UTC+2" in output
    assert "0123abcd" not in output


def test_a_bad_trmnl_setting_never_stops_other_commands(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", "http://not-https.test")
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )

    assert run(["fetch"]) == 0


def test_render_writes_the_panels_own_png_format(
    monkeypatch: pytest.MonkeyPatch, snapshot: object, tmp_path: Path
) -> None:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )
    output = tmp_path / "out.png"

    assert run(["render", "--panel", "trmnl-x", "-o", str(output)]) == 0

    data = output.read_bytes()
    assert (data[24], data[25]) == (4, 3), "4-bit palette PNG, as push sends"


@responses.activate
def test_push_end_to_end_says_why_numbers_are_old_and_never_leaks_the_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    snapshot: StatsSnapshot,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Real cache, render, encoder, and HTTP code; only the network is faked.
    The stats source is down, so the last snapshot is pushed with a warning
    a cron log would keep, both on the site's clock, as the frame's footer
    is. A redirect from TRMNL then fails the run."""
    snapshot = replace(snapshot, utc_offset=timedelta(hours=2))
    webhook = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
    monkeypatch.setattr(sys, "argv", ["sop", "push"])
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_PANEL", "trmnl-bwry")
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", webhook)
    SnapshotCache(tmp_path, key=cache_key(load_config())).save(snapshot)
    responses.get("https://stats.example/v1/stats.json", status=500)
    responses.post(webhook, json={"data": {"message": "ok"}})

    with caplog.at_level(logging.WARNING), pytest.raises(SystemExit) as done:
        sop.cli.main()

    assert done.value.code == 0
    uploaded = responses.calls[-1].request.body
    assert (uploaded[24], uploaded[25]) == (2, 3)
    assert "numbers from 2026-07-27 14:34 UTC+2" in capsys.readouterr().out
    assert "Could not fetch fresh stats" in caplog.text
    assert "fetched at 2026-07-27 14:34 UTC+2" in caplog.text

    responses.replace(
        responses.POST, webhook, status=302, headers={"Location": "/login"}
    )
    with pytest.raises(SystemExit) as failed:
        sop.cli.main()

    assert failed.value.code == 1
    streams = capsys.readouterr()
    assert "redirect" in streams.err
    assert "0123abcd" not in streams.err + streams.out + caplog.text


def test_serve_never_starts_flasks_debugger(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    """FLASK_DEBUG in the environment, or in a .env Flask would find on its
    own, must not turn the stats server into an interactive debugger."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.setenv("SOP_SERVE_TOKEN", "serve-secret")
    monkeypatch.setenv("FLASK_DEBUG", "1")
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )
    started: dict[str, object] = {}

    def recording_run_simple(
        host: str, port: int, app: object, **options: object
    ) -> None:
        started.update(options, host=host, port=port)

    monkeypatch.setattr("werkzeug.serving.run_simple", recording_run_simple)

    assert run(["serve", "--host", "0.0.0.0", "--port", "5050"]) == 0

    assert (started["host"], started["port"]) == ("0.0.0.0", 5050)
    assert started["use_debugger"] is False
    assert started["use_reloader"] is False


def test_display_always_asks_for_the_latest_numbers(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    """Run hourly from cron, the previous run's snapshot is an hour old give or
    take a second, so reusing it while it is "fresh" would redraw the last
    hour's numbers on about every other run."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    ages: list[float] = []

    def get_snapshot(max_age: float) -> object:
        ages.append(max_age)
        return snapshot

    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=get_snapshot),
    )
    shown: list[tuple[int, int]] = []
    panel = SimpleNamespace(
        show=lambda image: shown.append(image.size), sleep=lambda: None
    )
    monkeypatch.setattr(sop.cli, "open_panel", lambda name: panel)

    assert run(["display", "--panel", "impression-7in3"]) == 0

    assert ages == [0]
    assert len(shown) == 1


def test_serve_refuses_a_network_address_without_a_token(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    """Without SOP_SERVE_TOKEN anyone who can reach the address can read the
    stats, so only localhost is allowed."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_SERVE_TOKEN", raising=False)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )
    started: list[str] = []
    monkeypatch.setattr(
        "werkzeug.serving.run_simple",
        lambda host, port, app, **options: started.append(host),
    )

    with pytest.raises(ConfigError, match="SOP_SERVE_TOKEN"):
        run(["serve", "--host", "0.0.0.0"])
    assert started == []

    assert run(["serve"]) == 0
    assert started == ["127.0.0.1"], "localhost needs no token"


def test_a_failed_panel_refresh_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """cron and systemd notice only a non-zero exit, and the panel still
    shows its previous frame."""
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )

    def broken(image: object) -> None:
        raise OSError("SPI bus busy")

    panel = SimpleNamespace(show=broken, sleep=lambda: None)
    monkeypatch.setattr(sop.cli, "open_panel", lambda name: panel)

    with caplog.at_level(logging.ERROR):
        assert run(["display", "--panel", "impression-7in3"]) == 1
    assert "Panel refresh failed" in caplog.text


def _display_with(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    show: Callable[[object], None],
    sleep: Callable[[], None],
) -> None:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=lambda max_age: snapshot),
    )
    panel = SimpleNamespace(show=show, sleep=sleep)
    monkeypatch.setattr(sop.cli, "open_panel", lambda name: panel)


def test_a_failed_panel_refresh_still_puts_the_panel_to_sleep(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    """Waveshare warns that a panel left powered between refreshes can be
    damaged, so a refresh that fails halfway must not skip the sleep."""
    slept: list[bool] = []

    def broken(image: object) -> None:
        raise OSError("SPI bus busy")

    _display_with(monkeypatch, snapshot, broken, lambda: slept.append(True))

    assert run(["display", "--panel", "waveshare-4in26"]) == 1
    assert slept == [True]


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, SystemExit])
def test_an_interrupted_refresh_still_puts_the_panel_to_sleep(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    interruption: type[BaseException],
) -> None:
    """Ctrl+C or a SystemExit must not skip the sleep either, and still ends
    the run."""
    slept: list[bool] = []

    def interrupted(image: object) -> None:
        raise interruption

    _display_with(monkeypatch, snapshot, interrupted, lambda: slept.append(True))

    with pytest.raises(interruption):
        run(["display", "--panel", "waveshare-4in26"])
    assert slept == [True]


def test_a_panel_that_does_not_go_to_sleep_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The new frame is up, so the log says the sleep failed, not the
    refresh, and cron and systemd still hear that the panel may be left
    powered."""
    shown: list[bool] = []

    def stuck() -> None:
        raise OSError("SPI write failed")

    _display_with(monkeypatch, snapshot, lambda image: shown.append(True), stuck)

    with caplog.at_level(logging.ERROR):
        assert run(["display", "--panel", "waveshare-4in26"]) == 1
    assert shown == [True]
    assert "did not go to sleep" in caplog.text
    assert "Panel refresh failed" not in caplog.text


def test_a_failed_refresh_and_a_failed_sleep_are_both_logged(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(image: object) -> None:
        raise OSError("SPI bus busy")

    def stuck() -> None:
        raise OSError("SPI write failed")

    _display_with(monkeypatch, snapshot, broken, stuck)

    with caplog.at_level(logging.ERROR):
        assert run(["display", "--panel", "waveshare-4in26"]) == 1
    assert "Panel refresh failed" in caplog.text
    assert "did not go to sleep" in caplog.text


def test_a_scheduled_push_waits_for_the_network_before_fetching(
    monkeypatch: pytest.MonkeyPatch, snapshot: object
) -> None:
    webhook = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", webhook)
    monkeypatch.setenv("SOP_PANEL", "trmnl")
    events: list[str] = []

    def get_snapshot(max_age: float) -> object:
        events.append("fetch")
        return snapshot

    monkeypatch.setattr(
        sop.cli,
        "build_service",
        lambda config: SimpleNamespace(get_snapshot=get_snapshot),
    )

    def wait_for_network(url: str) -> bool:
        events.append(f"wait {url}")
        return True

    monkeypatch.setattr(sop.cli, "wait_for_network", wait_for_network)
    monkeypatch.setattr(sop.cli, "push_png", lambda png, url: events.append("push"))

    assert run(["push"]) == 0
    assert run(["push", "--wait-for-network"]) == 0

    assert events == ["fetch", "push", f"wait {webhook}", "fetch", "push"]


def test_schedule_installs_for_this_folder_only_once_push_can_work(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SOP_PANEL", "trmnl-bwry")
    monkeypatch.delenv("SOP_TRMNL_WEBHOOK_URL", raising=False)
    host = SimpleNamespace(system="Darwin")
    monkeypatch.setattr(sop.cli, "this_host", lambda: host)
    calls: list[tuple[str, object]] = []

    def install(checkout: Path, given: object, *, every: int) -> str:
        calls.append(("install", checkout, every))
        assert given is host
        return "Scheduled."

    def remove(given: object) -> str:
        calls.append(("remove", given))
        return "Removed."

    monkeypatch.setattr(sop.cli, "install_schedule", install)
    monkeypatch.setattr(sop.cli, "remove_schedule", remove)

    with pytest.raises(ConfigError, match="SOP_TRMNL_WEBHOOK_URL"):
        run(["schedule"])
    assert calls == [], "a push that cannot work is never scheduled"

    monkeypatch.setenv(
        "SOP_TRMNL_WEBHOOK_URL",
        "https://trmnl.com/api/plugin_settings/0123abcd-test/image",
    )
    assert run(["schedule"]) == 0
    assert run(["schedule", "--every", "6"]) == 0
    assert run(["schedule", "--remove"]) == 0

    assert calls == [
        ("install", tmp_path, 3),
        ("install", tmp_path, 6),
        ("remove", host),
    ]
    assert capsys.readouterr().out == "Scheduled.\nScheduled.\nRemoved.\n"
    with pytest.raises(SystemExit):
        run(["schedule", "--every", "5"])
