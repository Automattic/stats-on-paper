from __future__ import annotations

from pathlib import Path

import pytest

from sop.config import ConfigError, app_refusal, load_config, require


def test_blank_settings_mean_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` ships optional settings as blank lines."""
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    for name in (
        "SOP_TOKEN_PATH",
        "SOP_CACHE_DIR",
        "WPCOM_REDIRECT_URI",
        "SOP_VIEW",
        "SOP_PERIOD",
    ):
        monkeypatch.setenv(name, "")

    config = load_config()

    assert config.cache_dir == Path.home() / ".cache" / "sop"
    assert config.redirect_uri == "http://localhost:7670/callback"
    assert config.view == "stats" and config.oauth_scope == "stats"
    assert config.period == "today"


def test_each_site_keeps_its_own_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two folders on one computer, for two sites, keep their own logins."""
    monkeypatch.delenv("SOP_TOKEN_PATH", raising=False)
    tokens = Path.home() / ".config" / "sop"

    monkeypatch.setenv("WPCOM_SITE", "Example.com")
    assert load_config().token_path == tokens / "token-example.com.json"
    monkeypatch.setenv("WPCOM_SITE", "café.example")
    assert load_config().token_path.name.startswith("token-caf_.example-")

    monkeypatch.setenv("SOP_TOKEN_PATH", "~/tokens/mine.json")
    assert load_config().token_path == Path.home() / "tokens" / "mine.json"


def test_a_bad_or_missing_setting_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    with pytest.raises(ConfigError, match=r"Missing WPCOM_SITE.*\.env\.example"):
        require(load_config(), "site")

    for name, value, message in (
        ("SOP_SERIES_DAYS", "many", "SOP_SERIES_DAYS must be a whole number"),
        # A pasted address fails the login's site check.
        ("WPCOM_SITE", "https://example.com", "WPCOM_SITE is the site's address"),
        # Any longer and every on-schedule frame would say "Refresh delayed".
        ("SOP_POLL_INTERVAL_SECONDS", "7201", "at most 7200"),
        ("SOP_SOURCE", "url", "Missing SOP_SOURCE_URL"),
        ("SOP_SOURCE", "jetpack", "'direct', 'parsely', or 'url'"),
        ("SOP_PERIOD", "week", "today, 7-days, 30-days"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ConfigError, match=message):
            load_config()
        monkeypatch.delenv(name)


def test_a_bad_parsely_setting_stops_only_parsely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SOP_SOURCE_URL", "http://stats.lan:5000")
    for name, value, message in (
        ("PARSELY_SITE_ID", "https://example.com", "PARSELY_SITE_ID is the Site ID"),
        ("PARSELY_TIME_ZONE", "Eastern", "America/New_York"),
        ("PARSELY_TIME_ZONE", "America", "PARSELY_TIME_ZONE is not a time zone"),
        ("PARSELY_TIME_ZONE", "America/", "PARSELY_TIME_ZONE is not a time zone"),
        ("PARSELY_TIME_ZONE", "../UTC", "PARSELY_TIME_ZONE is not a time zone"),
        # A fixed offset, which would be an hour off all summer.
        ("PARSELY_TIME_ZONE", "EST", "PARSELY_TIME_ZONE is not a time zone"),
    ):
        monkeypatch.setenv(name, value)
        monkeypatch.setenv("SOP_SOURCE", "parsely")
        with pytest.raises(ConfigError, match=message):
            load_config()
        for source in ("direct", "url"):
            monkeypatch.setenv("SOP_SOURCE", source)
            assert load_config().source == source
        monkeypatch.delenv(name)


def test_login_uses_the_shared_app_unless_another_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stats on Paper's app is Native: WordPress.com asks it for no secret, so
    only its ID is in the repository. A secret set with it would go to an app
    it does not belong to; loading still works, as a push needs no app."""
    for name in ("WPCOM_CLIENT_ID", "WPCOM_CLIENT_SECRET", "WPCOM_REDIRECT_URI"):
        monkeypatch.setenv(name, "")
    shared = load_config()
    assert (shared.client_id, shared.client_secret) == ("155360", None)
    assert app_refusal(shared) is None

    monkeypatch.setenv("WPCOM_CLIENT_SECRET", "s3cret-value")
    refusal = app_refusal(load_config())
    assert refusal is not None and "WPCOM_CLIENT_ID" in refusal
    assert "s3cret-value" not in refusal

    monkeypatch.setenv("WPCOM_CLIENT_ID", "100001")
    monkeypatch.setenv("WPCOM_REDIRECT_URI", "http://localhost/callback")
    own = load_config()
    assert not own.uses_shared_app and app_refusal(own) is None
    monkeypatch.setenv("WPCOM_CLIENT_SECRET", "")
    assert load_config().client_secret is None, "a Native app needs no secret"
