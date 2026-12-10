from __future__ import annotations

from pathlib import Path

import pytest

from sop.config import ConfigError, load_config, require


def test_missing_config_names_the_variable_and_the_example(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    """Commands load once and then state what they need; the error names the
    variable to set and points at .env.example."""
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    monkeypatch.delenv("SOP_SOURCE", raising=False)
    monkeypatch.chdir(tmp_path)

    config = load_config()
    with pytest.raises(ConfigError, match="Missing WPCOM_SITE") as caught:
        require(config, "site")
    assert ".env.example" in str(caught.value)

    monkeypatch.setenv("WPCOM_SITE", "example.com")
    require(load_config(), "site")


def test_url_source_requires_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOP_SOURCE", "url")
    monkeypatch.delenv("SOP_SOURCE_URL", raising=False)

    with pytest.raises(ConfigError, match="Missing SOP_SOURCE_URL"):
        load_config()


def test_token_path_is_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOP_TOKEN_PATH", "~/tokens/example.com.json")

    assert load_config().token_path == Path.home() / "tokens" / "example.com.json"


def test_each_site_keeps_its_own_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two Stats on Paper folders on one computer, for two sites, must not
    overwrite each other's login. A global token covers every site, so it
    keeps the one shared file."""
    monkeypatch.delenv("SOP_TOKEN_PATH", raising=False)
    monkeypatch.delenv("WPCOM_SCOPE", raising=False)
    tokens = Path.home() / ".config" / "sop"

    monkeypatch.setenv("WPCOM_SITE", "Example.com")
    assert load_config().token_path == tokens / "token-example.com.json"
    monkeypatch.setenv("WPCOM_SITE", "data.blog")
    assert load_config().token_path == tokens / "token-data.blog.json"

    monkeypatch.setenv("WPCOM_SCOPE", "site")
    assert load_config().token_path == tokens / "token-data.blog.json"

    monkeypatch.setenv("WPCOM_SCOPE", "global")
    assert load_config().token_path == tokens / "token.json"


def test_invalid_values_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value, message in (
        (
            "WPCOM_SCOPE",
            "everything",
            "WPCOM_SCOPE must be 'stats', 'site', or 'global'",
        ),
        ("SOP_SERIES_DAYS", "many", "SOP_SERIES_DAYS must be a whole number"),
        # A pasted address would fail the login's site check and head every
        # frame with "https".
        ("WPCOM_SITE", "https://example.com", "WPCOM_SITE is the site's address"),
        ("WPCOM_SITE", "example.com/", "WPCOM_SITE is the site's address"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ConfigError, match=message):
            load_config()
        monkeypatch.delenv(name)


def test_blank_values_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` ships optional settings as blank lines. Copied verbatim,
    a blank must mean "use the default", not the current directory."""
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    for name in (
        "SOP_TOKEN_PATH",
        "SOP_CACHE_DIR",
        "WPCOM_SCOPE",
        "WPCOM_REDIRECT_URI",
    ):
        monkeypatch.setenv(name, "")

    config = load_config()

    assert config.token_path == Path.home() / ".config" / "sop" / "token.json"
    assert config.cache_dir == Path.home() / ".cache" / "sop"
    assert config.oauth_scope == "stats"
    assert config.redirect_uri == "http://localhost:7670/callback"


def test_a_poll_interval_the_panel_would_call_delayed_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The panel marks numbers older than two hours "Refresh delayed". A longer
    interval would show that warning on every on-schedule frame."""
    monkeypatch.setenv("SOP_POLL_INTERVAL_SECONDS", "7201")
    with pytest.raises(ConfigError, match="at most 7200"):
        load_config()

    monkeypatch.setenv("SOP_POLL_INTERVAL_SECONDS", "7200")
    assert load_config().poll_interval_seconds == 7200
