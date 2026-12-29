from __future__ import annotations

import io
import logging
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import responses
from flask import Flask
from PIL import Image

import sop.cli
from sop.cache import SnapshotCache
from sop.cli import build_parser, run
from sop.config import Config, ConfigError, load_config
from sop.models import StatsSnapshot
from sop.service import cache_key

WEBHOOK = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"


class FakeService:
    """Stands in for `build_service`, recording what each command asked for."""

    def __init__(self, snapshot: StatsSnapshot) -> None:
        self.snapshot = snapshot
        self.configs: list[Config] = []
        self.ages: list[float] = []

    def build(self, config: Config) -> FakeService:
        self.configs.append(config)
        return self

    def get_snapshot(self, max_age: float) -> StatsSnapshot:
        self.ages.append(max_age)
        return self.snapshot


@pytest.fixture
def service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, snapshot: StatsSnapshot
) -> FakeService:
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path / "cache"))
    for name in (
        "SOP_SOURCE",
        "SOP_VIEW",
        "SOP_PERIOD",
        "SOP_PANEL",
        "SOP_TRMNL_WEBHOOK_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    fake = FakeService(snapshot)
    monkeypatch.setattr(sop.cli, "build_service", fake.build)
    return fake


def test_fetch_prints_the_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    service: FakeService,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", "http://not-https.test")
    assert run(["fetch"]) == 0, "only push reads the TRMNL settings"
    assert capsys.readouterr().out.startswith('{\n  "schema": 2,')

    monkeypatch.delenv("WPCOM_SITE")
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.local")
    assert run(["fetch"]) == 0, "a second sop needs no site"


def test_login_needs_only_the_site(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Stats on Paper's shared app logs in, so a fresh .env needs no app."""
    for name in ("WPCOM_CLIENT_ID", "WPCOM_CLIENT_SECRET", "SOP_SOURCE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WPCOM_SITE", "example.com")
    used: list[Config] = []

    def fake_login(config: Config, *, manual: bool) -> Path:
        used.append(config)
        return tmp_path / "token.json"

    monkeypatch.setattr(sop.cli, "login", fake_login)

    assert run(["login"]) == 0
    assert used[0].uses_shared_app


def test_flags_override_settings_and_the_screen_decides_the_fetch(
    monkeypatch: pytest.MonkeyPatch, service: FakeService, tmp_path: Path
) -> None:
    calls: list[tuple[str, str, str]] = []

    def recording_render(
        snap: object, profile: object, *, view: str, period: str
    ) -> object:
        calls.append((profile.name, view, period))
        return Image.new("RGB", (4, 4))

    monkeypatch.setattr(sop.cli, "render", recording_render)
    output = str(tmp_path / "out.png")
    monkeypatch.setenv("SOP_PANEL", "trmnl")

    assert run(["render", "--view", "commerce", "-o", output]) == 0
    assert calls[-1] == ("trmnl", "commerce", "today"), "flag beats SOP_VIEW"
    assert service.configs[-1].commerce, "the store screen fetches the orders"

    assert run(["render", "--panel", "waveshare-2in13", "-o", output]) == 0
    assert calls[-1] == ("waveshare-2in13", "stats", "today")
    assert not service.configs[-1].commerce

    monkeypatch.setenv("SOP_PERIOD", "7-days")
    assert run(["render", "-o", output]) == 0
    assert calls[-1] == ("trmnl", "stats", "7-days")
    assert run(["render", "--period", "30-days", "-o", output]) == 0
    assert calls[-1] == ("trmnl", "stats", "30-days")
    for command in ("push", "display"):
        flags = build_parser().parse_args([command, "--period", "7-days"])
        assert flags.period == "7-days"

    monkeypatch.delenv("SOP_PANEL")
    with pytest.raises(ConfigError, match="Missing SOP_PANEL"):
        run(["render", "-o", output])


def test_a_snapshot_without_orders_says_where_to_set_the_screen(
    monkeypatch: pytest.MonkeyPatch, service: FakeService, tmp_path: Path
) -> None:
    """Only a snapshot from another sop serve can lack them."""
    service.snapshot = replace(service.snapshot, commerce=None)
    monkeypatch.setenv("SOP_PANEL", "trmnl")

    with pytest.raises(ConfigError, match="SOP_VIEW=commerce on the sop serve"):
        run(["render", "--view", "commerce", "-o", str(tmp_path / "o.png")])

    month = ["render", "--period", "30-days", "-o", str(tmp_path / "o.png")]
    with pytest.raises(ConfigError, match=r"3 of the last 30 days\. Choose a shorter"):
        run(month)
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    with pytest.raises(ConfigError, match="SOP_SERIES_DAYS to 30 or more on the sop"):
        run(month)


def test_push_checks_every_setting_before_fetching(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    """The webhook URL is the plugin's only credential, so it is never echoed."""
    for name, value, message in (
        (None, None, "SOP_TRMNL_WEBHOOK_URL is missing"),
        ("SOP_TRMNL_WEBHOOK_URL", "http://trmnl.test/0123abcd", "https://"),
        ("SOP_TRMNL_WEBHOOK_URL", "HTTPS://trmnl.test/0123abcd", "Set SOP_PANEL"),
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
    assert service.configs == []


def test_push_sends_each_trmnl_model_the_frame_render_draws(
    monkeypatch: pytest.MonkeyPatch,
    service: FakeService,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fresh numbers every time, dated on the site's clock as the footer is. A
    scheduled push first waits for the network, then fetches."""
    service.snapshot = replace(service.snapshot, utc_offset=timedelta(hours=2))
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("SOP_PANEL", "trmnl-x")
    uploads: list[bytes] = []
    waited_after_fetches: list[int] = []

    def recording_push(png: bytes, url: str) -> None:
        assert url == WEBHOOK
        uploads.append(png)

    def wait_for_network(url: str) -> bool:
        waited_after_fetches.append(len(service.ages))
        return True

    monkeypatch.setattr(sop.cli, "push_png", recording_push)
    monkeypatch.setattr(sop.cli, "wait_for_network", wait_for_network)

    assert run(["push"]) == 0
    assert run(["push", "--panel", "trmnl-bwry", "--wait-for-network"]) == 0
    assert run(["push", "--panel", "trmnl"]) == 0

    formats = [(Image.open(io.BytesIO(png)).size, png[24], png[25]) for png in uploads]
    assert formats == [((1872, 1404), 4, 3), ((800, 480), 2, 3), ((800, 480), 1, 0)]
    assert service.ages == [0, 0, 0]
    assert waited_after_fetches == [1]
    output = capsys.readouterr().out
    assert "Sent the trmnl-bwry screen" in output
    assert "numbers from 2026-07-27 14:34 UTC+2" in output
    assert "0123abcd" not in output

    drawn = tmp_path / "out.png"
    assert run(["render", "--panel", "trmnl", "-o", str(drawn)]) == 0
    assert drawn.read_bytes() == uploads[-1]


@responses.activate
def test_push_end_to_end_says_why_numbers_are_old_and_never_leaks_the_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    snapshot: StatsSnapshot,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Real cache, render, encoder and HTTP code. The stats source is down, so
    the last snapshot goes out with a warning; then TRMNL redirects."""
    snapshot = replace(snapshot, utc_offset=timedelta(hours=2))
    monkeypatch.setattr(sys, "argv", ["sop", "push"])
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.setenv("SOP_SOURCE_URL", "https://stats.example")
    monkeypatch.setenv("SOP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SOP_PANEL", "trmnl-bwry")
    monkeypatch.delenv("SOP_VIEW", raising=False)
    monkeypatch.delenv("SOP_PERIOD", raising=False)
    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", WEBHOOK)
    SnapshotCache(tmp_path, key=cache_key(load_config())).save(snapshot)
    responses.get("https://stats.example/v1/stats.json", status=500)
    responses.post(WEBHOOK, json={"data": {"message": "ok"}})

    with caplog.at_level(logging.WARNING), pytest.raises(SystemExit) as done:
        sop.cli.main()

    assert done.value.code == 0
    assert "numbers from 2026-07-27 14:34 UTC+2" in capsys.readouterr().out
    assert "Could not fetch fresh stats" in caplog.text
    assert "fetched at 2026-07-27 14:34 UTC+2" in caplog.text

    responses.replace(
        responses.POST, WEBHOOK, status=302, headers={"Location": "/login"}
    )
    with pytest.raises(SystemExit) as failed:
        sop.cli.main()

    assert failed.value.code == 1
    streams = capsys.readouterr()
    assert "redirect" in streams.err
    assert "0123abcd" not in streams.err + streams.out + caplog.text


def test_serve_needs_a_token_off_localhost_and_never_debugs(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    """Without SOP_SERVE_TOKEN anyone who can reach the address reads the
    stats. FLASK_DEBUG must not turn the server into an interactive debugger."""
    monkeypatch.delenv("SOP_SERVE_TOKEN", raising=False)
    monkeypatch.setenv("FLASK_DEBUG", "1")
    started: list[tuple[str, int, object, object]] = []
    apps: list[Flask] = []

    def run_simple(host: str, port: int, app: Flask, **options: object) -> None:
        apps.append(app)
        started.append((host, port, options["use_debugger"], options["use_reloader"]))

    monkeypatch.setattr("werkzeug.serving.run_simple", run_simple)

    with pytest.raises(ConfigError, match="SOP_SERVE_TOKEN"):
        run(["serve", "--host", "0.0.0.0"])
    monkeypatch.setenv("SOP_PERIOD", "7-days")
    assert run(["serve"]) == 0
    screen = apps[0].test_client().get("/v1/screen.png")
    assert "3 of the last 7 days" in screen.json["error"], "SOP_PERIOD is the default"
    monkeypatch.setenv("SOP_SERVE_TOKEN", "serve-secret")
    assert run(["serve", "--host", "0.0.0.0", "--port", "5050"]) == 0

    assert started == [
        ("127.0.0.1", 5000, False, False),
        ("0.0.0.0", 5050, False, False),
    ]


@pytest.mark.parametrize(
    ("refresh_fails", "sleep_fails"), [(False, False), (True, False), (False, True)]
)
def test_display_always_puts_the_panel_to_sleep(
    monkeypatch: pytest.MonkeyPatch,
    service: FakeService,
    caplog: pytest.LogCaptureFixture,
    refresh_fails: bool,
    sleep_fails: bool,
) -> None:
    """Waveshare warns that a panel left powered between refreshes can be
    damaged. cron and systemd notice a failure only by the exit status."""
    slept: list[bool] = []

    def show(image: object) -> None:
        if refresh_fails:
            raise OSError("SPI bus busy")

    def sleep() -> None:
        slept.append(True)
        if sleep_fails:
            raise OSError("SPI write failed")

    panel = SimpleNamespace(show=show, sleep=sleep)
    monkeypatch.setattr(sop.cli, "open_panel", lambda name: panel)

    with caplog.at_level(logging.ERROR):
        status = run(["display", "--panel", "waveshare-4in26"])

    assert status == int(refresh_fails or sleep_fails)
    assert slept == [True]
    assert service.ages == [0], "a display always asks for the latest numbers"
    assert ("Panel refresh failed" in caplog.text) is refresh_fails
    assert ("did not go to sleep" in caplog.text) is sleep_fails


def test_an_interrupted_refresh_still_puts_the_panel_to_sleep(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    slept: list[bool] = []

    def interrupted(image: object) -> None:
        raise KeyboardInterrupt

    panel = SimpleNamespace(show=interrupted, sleep=lambda: slept.append(True))
    monkeypatch.setattr(sop.cli, "open_panel", lambda name: panel)

    with pytest.raises(KeyboardInterrupt):
        run(["display", "--panel", "waveshare-4in26"])
    assert slept == [True]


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
    calls: list[tuple[object, ...]] = []

    def install(checkout: Path, given: object, *, every: int) -> str:
        calls.append(("install", checkout, given, every))
        return "Scheduled."

    def remove(given: object) -> str:
        calls.append(("remove", given))
        return "Removed."

    monkeypatch.setattr(sop.cli, "install_schedule", install)
    monkeypatch.setattr(sop.cli, "remove_schedule", remove)

    with pytest.raises(ConfigError, match="SOP_TRMNL_WEBHOOK_URL"):
        run(["schedule"])
    assert calls == [], "a push that cannot work is never scheduled"

    monkeypatch.setenv("SOP_TRMNL_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("SOP_PERIOD", "30-days")
    monkeypatch.setenv("SOP_SERIES_DAYS", "14")
    with pytest.raises(ConfigError, match="SOP_SERIES_DAYS to 30 or more"):
        run(["schedule"])
    assert calls == []

    monkeypatch.setenv("SOP_SERIES_DAYS", "30")
    assert run(["schedule"]) == 0
    assert run(["schedule", "--every", "6"]) == 0
    assert run(["schedule", "--remove"]) == 0

    assert calls == [
        ("install", tmp_path, host, 3),
        ("install", tmp_path, host, 6),
        ("remove", host),
    ]
    assert capsys.readouterr().out == "Scheduled.\nScheduled.\nRemoved.\n"
    with pytest.raises(SystemExit):
        run(["schedule", "--every", "5"])


def test_a_broken_setting_never_keeps_the_schedule_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removing the schedule needs no setting, so a typo in .env, the likely
    reason push.log fills with errors, cannot stop it being removed."""
    monkeypatch.setenv("SOP_SERIES_DAYS", "thirty")
    host = SimpleNamespace(system="Linux")
    monkeypatch.setattr(sop.cli, "this_host", lambda: host)
    removed: list[object] = []
    monkeypatch.setattr(
        sop.cli, "remove_schedule", lambda given: removed.append(given) or "Removed."
    )

    assert run(["schedule", "--remove"]) == 0
    assert removed == [host]
    with pytest.raises(ConfigError, match="SOP_SERIES_DAYS"):
        run(["schedule"])
