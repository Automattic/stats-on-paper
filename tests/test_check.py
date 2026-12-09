"""`sop check`: what a TRMNL setup still needs, without showing a secret."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import sop.cli
from sop.auth import AuthError, save_token
from sop.check import push_setup
from sop.cli import run
from sop.config import Config, ConfigError
from sop.files import write_private_json
from sop.schedule import ScheduleState
from sop.service import build_service

SECRET = "s3cret-value"
WEBHOOK = "https://trmnl.com/api/plugin_settings/0123abcd-test/image"
SCHEDULE = ScheduleState(supported=True, installed=True, detail="every hour")
UNSCHEDULED = ScheduleState(
    supported=True, installed=False, detail="Not set up. Run `uv run sop schedule`."
)


def _blank(tmp_path: Path) -> Config:
    return Config(
        client_id=None,
        client_secret=None,
        site=None,
        oauth_scope="stats",
        redirect_uri="http://localhost:7670/callback",
        token_path=tmp_path / "token.json",
        cache_dir=tmp_path,
        series_days=30,
        poll_interval_seconds=3600,
        source="direct",
        source_url=None,
        serve_token=None,
        commerce=False,
        view="stats",
        panel=None,
        trmnl_webhook_url=None,
    )


def _complete(tmp_path: Path) -> Config:
    config = replace(
        _blank(tmp_path),
        client_id="146320",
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


def test_a_fresh_install_lists_each_step_and_how_to_do_it(tmp_path: Path) -> None:
    steps = {
        step.name: step for step in push_setup(_blank(tmp_path), schedule=UNSCHEDULED)
    }

    assert not any(
        step.done for name, step in steps.items() if step.required and name != "Screen"
    )
    assert steps["Screen"].done, "the traffic screen needs nothing set"
    assert "WPCOM_SITE" in steps["Site"].detail
    app = steps["WordPress.com app"].detail
    assert "https://developer.wordpress.com/apps/new" in app
    assert "http://localhost:7670/callback" in app, "the exact URL to register"
    assert "sop login" in steps["WordPress.com login"].detail
    assert "Webhook Image" in steps["TRMNL plugin"].detail
    assert "trmnl-bwry" in steps["TRMNL model"].detail
    assert "Timezone" not in steps, "WordPress.com names the site's day"
    assert steps["Hourly schedule"].required, "the screen never changes without it"
    assert "sop schedule" in steps["Hourly schedule"].detail


def test_a_finished_install_is_ready(tmp_path: Path) -> None:
    steps = push_setup(_complete(tmp_path), schedule=SCHEDULE)

    assert all(step.done for step in steps), [s for s in steps if not s.done]
    details = " ".join(step.detail for step in steps)
    assert "example.com" in details
    assert "TRMNL OG (B/W/R/Y)" in details


def test_check_says_which_screen_a_push_draws(tmp_path: Path) -> None:
    """Only some sites are stores, so the screen is the person's choice, and
    check names it. The store screen needs the store's data fetched, which
    a site without a store cannot give."""

    def screen(config: Config) -> object:
        steps = {step.name: step for step in push_setup(config, schedule=SCHEDULE)}
        return steps["Screen"]

    traffic = screen(_complete(tmp_path))
    assert traffic.done and traffic.detail.startswith("traffic")
    assert "SOP_VIEW=commerce" in traffic.detail, "how a store shows its sales"

    store = screen(
        replace(_complete(tmp_path), view="commerce", commerce=True, oauth_scope="site")
    )
    assert store.done and store.detail.startswith("store")

    # WordPress.com's orders endpoint refuses a login that may only read
    # stats, and SOP_COMMERCE=true fetches orders on either screen.
    for view in ("commerce", "stats"):
        stats_only = screen(replace(_complete(tmp_path), view=view, commerce=True))
        assert not stats_only.done, view
        assert "WPCOM_SCOPE=site" in stats_only.detail
        assert "sop login" in stats_only.detail

    # A login made for every site, such as the shared one copied from another
    # machine, reads orders whatever WPCOM_SCOPE asks the next login for.
    shared = replace(_complete(tmp_path), view="commerce", commerce=True)
    save_token(
        {"access_token": "t", "scope": "global", "blog_id": 0},
        shared.token_path,
    )
    assert screen(shared).done

    unfetched = screen(replace(_complete(tmp_path), view="commerce"))
    assert not unfetched.done
    assert "SOP_COMMERCE=true" in unfetched.detail
    assert "SOP_VIEW=stats" in unfetched.detail, "the way back for a site with no store"

    upstream = screen(
        replace(
            _complete(tmp_path),
            source="url",
            source_url="https://stats.example",
            view="commerce",
        )
    )
    assert upstream.done, "the sop serve it reads from does the fetching"
    assert "sop serve" in upstream.detail
    assert "stats.example" not in upstream.detail, "the Stats source step names it"

    upstream_traffic = screen(
        replace(_complete(tmp_path), source="url", source_url="https://stats.example")
    )
    assert "sop serve" in upstream_traffic.detail, "where a store's data is fetched"

    mistyped = screen(replace(_complete(tmp_path), view="orders"))
    assert not mistyped.done and "stats or commerce" in mistyped.detail


def test_a_stats_login_is_not_the_wider_login_asked_for(tmp_path: Path) -> None:
    """Changing WPCOM_SCOPE does not change the saved token: until `sop login`
    runs again, the old one still reads only stats."""
    config = replace(_complete(tmp_path), oauth_scope="site")
    save_token(
        {
            "access_token": "t",
            "blog_id": 1,
            "verified_site": "example.com",
            "scope": "stats",
        },
        config.token_path,
    )

    login = next(
        s
        for s in push_setup(config, schedule=UNSCHEDULED)
        if s.name == "WordPress.com login"
    )

    assert not login.done
    assert "WPCOM_SCOPE=site" in login.detail and "sop login" in login.detail


def test_a_working_login_needs_no_app_settings(tmp_path: Path) -> None:
    """`sop push` reads only the saved login, never the app's ID and secret,
    so a login copied to another machine without them is ready to push."""
    config = replace(_complete(tmp_path), client_id=None, client_secret=None)

    steps = {step.name: step for step in push_setup(config, schedule=SCHEDULE)}

    assert steps["WordPress.com login"].done
    assert steps["WordPress.com app"].done
    assert all(step.done for step in steps.values() if step.required)


def test_a_login_without_its_access_token_is_not_a_login(tmp_path: Path) -> None:
    """A token file that names the site but lost its access_token, such as a
    copy edited by hand, cannot push, so it is not a login either, and the
    app is still needed to make one."""
    config = replace(_complete(tmp_path), client_id=None, client_secret=None)
    write_private_json(
        config.token_path, {"blog_id": 1, "verified_site": "example.com"}
    )

    steps = {step.name: step for step in push_setup(config, schedule=SCHEDULE)}
    with pytest.raises(AuthError) as refused:
        build_service(config)

    assert not steps["WordPress.com login"].done
    assert "access_token" in str(refused.value)
    assert not steps["WordPress.com app"].done


def test_a_token_for_another_site_is_not_a_login(tmp_path: Path) -> None:
    config = replace(_complete(tmp_path), site="other.example")

    login = next(
        s
        for s in push_setup(config, schedule=UNSCHEDULED)
        if s.name == "WordPress.com login"
    )

    assert not login.done
    assert "other.example" in login.detail


def test_a_second_sop_serve_needs_no_wordpress_login(tmp_path: Path) -> None:
    config = replace(
        _complete(tmp_path), source="url", source_url="https://stats.example"
    )

    steps = {step.name: step for step in push_setup(config, schedule=SCHEDULE)}

    assert "WordPress.com login" not in steps
    assert steps["Stats source"].done


def test_check_refuses_the_plain_http_source_that_push_refuses(tmp_path: Path) -> None:
    """`sop push` will not send SOP_SERVE_TOKEN in plain text beyond this
    network, so `sop check` must not call that setup ready."""
    config = replace(
        _complete(tmp_path),
        source="url",
        source_url="http://stats.example:5000",
        serve_token=SECRET,
    )

    source = next(
        s for s in push_setup(config, schedule=SCHEDULE) if s.name == "Stats source"
    )
    with pytest.raises(ConfigError) as refused:
        build_service(config)

    assert not source.done
    assert source.detail == str(refused.value)
    assert SECRET not in source.detail

    on_this_network = replace(config, source_url="http://192.168.1.20:5000")
    assert all(
        step.done
        for step in push_setup(on_this_network, schedule=SCHEDULE)
        if step.name == "Stats source"
    )


def test_check_and_push_refuse_a_source_url_they_cannot_use(tmp_path: Path) -> None:
    """An address without http:// or https:// cannot be fetched at all, so
    neither command may treat it as set. A host written as one number, or in
    hex, is the internet address the system reads it as, not a local name.
    A port that is not a number fails every request; a query or fragment
    would swallow the path `sop push` adds; a password in the address would
    be printed beside the step."""
    for url, token in (
        ("192.168.1.20:5000", None),
        ("stats.example.com", SECRET),
        ("http://134744072:5000", SECRET),
        ("http://0x08080808:5000", SECRET),
        ("http://localhost:five", None),
        ("https://stats.example/?site=1", None),
        ("https://stats.example/#top", None),
        (f"https://me:{SECRET}@stats.example", None),
    ):
        config = replace(
            _complete(tmp_path), source="url", source_url=url, serve_token=token
        )

        source = next(
            s for s in push_setup(config, schedule=SCHEDULE) if s.name == "Stats source"
        )
        with pytest.raises(ConfigError) as refused:
            build_service(config)

        assert not source.done, url
        assert source.detail == str(refused.value)
        assert "SOP_SOURCE_URL" in source.detail
        assert SECRET not in source.detail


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
