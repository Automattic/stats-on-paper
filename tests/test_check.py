"""`sop check`: what a TRMNL setup still needs, without showing a secret."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import responses

import sop.cli
from sop.auth import AuthError, save_token
from sop.check import Step, push_setup
from sop.cli import run
from sop.config import SHARED_CLIENT_ID, Config, ConfigError
from sop.files import write_private_json
from sop.models import StatsSnapshot
from sop.schedule import ScheduleState
from sop.service import build_service
from sop.trmnl import PushError

SECRET = "s3cret-value"
WEBHOOK = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
SCHEDULE = ScheduleState(supported=True, installed=True, detail="every 3 hours")
UNSCHEDULED = ScheduleState(
    supported=True, installed=False, detail="Not set up. Run `uv run sop schedule`."
)


def _blank(tmp_path: Path) -> Config:
    return Config(
        client_id=SHARED_CLIENT_ID,
        client_secret=None,
        site=None,
        redirect_uri="http://localhost:7670/callback",
        token_path=tmp_path / "token.json",
        cache_dir=tmp_path,
        series_days=30,
        poll_interval_seconds=3600,
        source="direct",
        source_url=None,
        parsely_site_id=None,
        parsely_api_secret=None,
        parsely_time_zone=None,
        serve_token=None,
        period="today",
        view="stats",
        panel=None,
        trmnl_webhook_url=None,
    )


def _complete(tmp_path: Path) -> Config:
    config = replace(
        _blank(tmp_path),
        client_id="100001",
        client_secret=SECRET,
        site="example.com",
        panel="trmnl-bwry",
        trmnl_webhook_url=WEBHOOK,
    )
    save_token(
        {"access_token": "t", "blog_id": 1, "verified_site": "example.com"},
        config.token_path,
    )
    return config


def _steps(config: Config, schedule: ScheduleState = SCHEDULE) -> dict[str, Step]:
    return {step.name: step for step in push_setup(config, schedule=schedule)}


def test_a_fresh_install_lists_each_step_and_how_to_do_it(tmp_path: Path) -> None:
    steps = _steps(_blank(tmp_path), UNSCHEDULED)

    done = [name for name, step in steps.items() if step.done]
    assert done == ["WordPress.com app", "Screen"], "the shared app logs in"
    assert "sop login" in steps["WordPress.com login"].detail
    assert "Webhook Image" in steps["TRMNL plugin"].detail
    assert "trmnl-bwry" in steps["TRMNL model"].detail
    assert steps["Schedule"].required, "the screen never changes without it"


def test_check_names_the_app_and_a_push_never_needs_it(tmp_path: Path) -> None:
    """`sop push` reads only the saved login. A secret left beside the shared
    app's ID stops `sop login`, so it blocks only while there is no login."""
    own = _complete(tmp_path)
    shared = replace(own, client_id=SHARED_CLIENT_ID, client_secret=None)
    leftover = replace(shared, client_secret=SECRET)

    for config in (own, shared):
        assert all(step.done for step in _steps(config).values())
    assert "TRMNL OG (B/W/R/Y)" in _steps(own)["TRMNL model"].detail
    assert "shared" in _steps(shared)["WordPress.com app"].detail
    detail = _steps(own)["WordPress.com app"].detail
    assert "WPCOM_CLIENT_SECRET" in detail and SECRET not in detail
    native = _steps(replace(own, client_secret=None))["WordPress.com app"]
    assert "a Web app also needs WPCOM_CLIENT_SECRET" in native.detail

    refused = _steps(leftover)["WordPress.com app"]
    assert not refused.done and not refused.required
    assert "WPCOM_CLIENT_SECRET" in refused.detail and SECRET not in refused.detail
    leftover.token_path.unlink()
    assert _steps(leftover)["WordPress.com app"].required


def test_a_token_that_cannot_push_is_not_a_login(tmp_path: Path) -> None:
    config = _complete(tmp_path)

    other_site = _steps(replace(config, site="other.example"))["WordPress.com login"]
    assert not other_site.done and "other.example" in other_site.detail

    # WordPress.com's orders endpoint refuses a login that reads only stats.
    stats_only = {"access_token": "t", "blog_id": 1, "scope": "stats"}
    save_token({**stats_only, "verified_site": "example.com"}, config.token_path)
    store = _steps(replace(config, view="commerce"))["WordPress.com login"]
    assert not store.done and "store screen" in store.detail

    write_private_json(
        config.token_path, {"blog_id": 1, "verified_site": "example.com"}
    )
    assert not _steps(config)["WordPress.com login"].done
    with pytest.raises(AuthError, match="access_token"):
        build_service(config)


def test_check_says_which_screen_a_push_draws(tmp_path: Path) -> None:
    def screen(config: Config) -> Step:
        return _steps(config)["Screen"]

    traffic = screen(_complete(tmp_path))
    assert traffic.done and "SOP_VIEW=commerce" in traffic.detail
    assert screen(replace(_complete(tmp_path), view="commerce")).done
    mistyped = screen(replace(_complete(tmp_path), view="orders"))
    assert not mistyped.done and "stats, commerce, or posts" in mistyped.detail

    for view in ("stats", "commerce"):
        week = screen(replace(_complete(tmp_path), view=view, period="7-days"))
        assert week.done and week.detail.startswith("last 7 days, ")
    month = replace(_complete(tmp_path), period="30-days", series_days=14)
    with pytest.raises(ConfigError) as refused:
        build_service(month)
    assert not screen(month).done
    assert screen(month).detail == str(refused.value)
    # The other `sop serve` decides how many days it fetches.
    reader = replace(month, source="url", source_url="https://stats.example")
    assert screen(reader).done


def test_check_and_push_agree_on_the_stats_source(tmp_path: Path) -> None:
    """A second `sop` needs no WordPress.com login, and check never calls ready
    a source address that push refuses. A host written as one number or in
    hex is an internet address; plain http beyond this network would send
    SOP_SERVE_TOKEN in the clear; a password in the address must not show."""

    def source(url: str) -> Config:
        return replace(
            _complete(tmp_path), source="url", source_url=url, serve_token=SECRET
        )

    on_this_network = _steps(source("http://192.168.1.20:5000"))
    assert on_this_network["Stats source"].done
    assert "WordPress.com login" not in on_this_network

    for url in (
        "192.168.1.20:5000",
        "http://stats.example:5000",
        "http://134744072:5000",
        "http://0x08080808:5000",
        "http://localhost:five",
        "https://stats.example/?site=1",
        f"https://me:{SECRET}@stats.example",
    ):
        step = _steps(source(url))["Stats source"]
        with pytest.raises(ConfigError) as refused:
            build_service(source(url))
        assert not step.done, url
        assert step.detail == str(refused.value)
        assert SECRET not in step.detail


def test_parsely_needs_its_own_settings_and_no_login(tmp_path: Path) -> None:
    """Check never calls ready a Parse.ly setup that push refuses."""
    names = ["Parse.ly site", "Parse.ly API secret", "Parse.ly time zone"]
    wordpress = _complete(tmp_path)
    blank = replace(wordpress, source="parsely", site=None)
    ready = replace(
        blank,
        parsely_site_id="example.com",
        parsely_api_secret=SECRET,
        parsely_time_zone="Europe/Berlin",
    )

    missing = _steps(blank)
    assert list(missing)[:3] == names
    assert not any(missing[name].done for name in names)
    assert "PARSELY_SITE_ID" in missing["Parse.ly site"].detail
    assert "PARSELY_API_SECRET" in missing["Parse.ly API secret"].detail
    assert "PARSELY_TIME_ZONE" in missing["Parse.ly time zone"].detail
    assert "WordPress.com login" not in missing
    fields = ("parsely_site_id", "parsely_api_secret", "parsely_time_zone")
    for name, field in zip(names, fields, strict=True):
        one_missing = _steps(replace(ready, **{field: None}))
        assert [key for key, step in one_missing.items() if not step.done] == [name]

    steps = _steps(ready)
    assert all(step.done for step in steps.values())
    assert steps["Parse.ly site"].detail == "example.com"
    assert "sop fetch" in steps["Parse.ly API secret"].detail, "check asks no one"
    assert "engaged minutes" in steps["Screen"].detail
    assert "SOP_VIEW=posts" in steps["Screen"].detail
    assert _steps(replace(ready, view="posts"))["Screen"].done
    # The dashboard shows the two on one page, so they can be swapped.
    swapped = _steps(replace(ready, parsely_site_id=SECRET))["Parse.ly site"]
    assert SECRET not in swapped.detail
    assert not any(SECRET in step.detail for step in steps.values())

    store = replace(ready, view="commerce")
    with pytest.raises(ConfigError) as refused:
        build_service(store)
    assert not _steps(store)["Screen"].done
    assert _steps(store)["Screen"].detail == str(refused.value)

    # Only the other `sop serve` knows what it counts, so check promises nothing.
    reader = replace(ready, source="url", source_url="https://stats.example")
    for view in ("stats", "posts", "commerce"):
        screen = _steps(replace(reader, view=view))["Screen"]
        assert screen.done and "sop serve it reads from has" in screen.detail

    posts = replace(wordpress, view="posts")
    with pytest.raises(ConfigError) as refused:
        build_service(posts)
    assert not _steps(posts)["Screen"].done
    assert _steps(posts)["Screen"].detail == str(refused.value)


def test_check_never_prints_a_secret_and_exits_by_readiness(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    complete = _complete(tmp_path)
    monkeypatch.setattr(sop.cli, "load_config", lambda: complete)
    monkeypatch.setattr(sop.cli, "read_schedule", lambda: SCHEDULE)

    assert run(["check"]) == 0
    done = capsys.readouterr().out

    monkeypatch.setattr(sop.cli, "read_schedule", lambda: UNSCHEDULED)
    assert run(["check"]) == 1, "setup is not finished until it is scheduled"
    ready = capsys.readouterr().out

    monkeypatch.setattr(sop.cli, "load_config", lambda: replace(complete, panel=None))
    assert run(["check"]) == 1
    missing = capsys.readouterr().out

    for output in (done, ready, missing):
        assert SECRET not in output
        assert "0123abcd" not in output
    assert "All set" in done
    assert "Ready to push" in ready and "uv run sop schedule" in ready
    assert "SOP_PANEL" in missing
    assert "1 step left before `sop push` can work" in missing, "schedule not counted"


@responses.activate
def test_check_repeats_why_the_last_push_failed_until_one_works(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    snapshot: StatsSnapshot,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A schedule fails where nobody looks. A corrected Webhook URL starts
    clean, and a failure to fetch counts as much as one to upload."""
    stats = "https://stats.example/v1/stats.json"
    config = replace(
        _complete(tmp_path),
        source="url",
        source_url="https://stats.example",
        cache_dir=tmp_path / "cache",
    )
    monkeypatch.setattr(sop.cli, "load_config", lambda: config)
    monkeypatch.setattr(sop.cli, "read_schedule", lambda: SCHEDULE)
    responses.get(stats, json=snapshot.to_public_json())
    responses.post(WEBHOOK, status=404)

    def check() -> tuple[int, str]:
        capsys.readouterr()
        return run(["check"]), capsys.readouterr().out

    assert check()[0] == 0, "no push yet is not a failed one"

    with pytest.raises(PushError):
        run(["push"])
    status, output = check()
    assert status == 1 and "All set" not in output
    assert "[ ] Last push: failed on " in output and "(404)" in output
    notes = [path for path in config.cache_dir.iterdir() if "push" in path.name]
    assert len(notes) == 1 and notes[0].stat().st_mode & 0o777 == 0o600
    assert "0123abcd" not in output + notes[0].name + notes[0].read_text()

    corrected = replace(config, trmnl_webhook_url=WEBHOOK.replace("0123", "4567"))
    assert "Last push" not in _steps(corrected)

    responses.replace(responses.POST, WEBHOOK, json={"data": {"message": "ok"}})
    assert run(["push"]) == 0
    assert check()[0] == 0

    responses.replace(responses.GET, stats, status=401)
    with pytest.raises(ConfigError, match="SOP_SERVE_TOKEN"):
        run(["push"])
    status, output = check()
    assert status == 1 and "SOP_SERVE_TOKEN" in output
