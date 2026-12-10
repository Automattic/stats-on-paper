from __future__ import annotations

from pathlib import Path

import pytest

from sop.config import ConfigError, load_config, require


def test_blank_settings_mean_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` ships optional settings as blank lines."""
    monkeypatch.delenv("WPCOM_SITE", raising=False)
    for name in ("SOP_TOKEN_PATH", "SOP_CACHE_DIR", "WPCOM_REDIRECT_URI", "SOP_VIEW"):
        monkeypatch.setenv(name, "")

    config = load_config()

    assert config.cache_dir == Path.home() / ".cache" / "sop"
    assert config.redirect_uri == "http://localhost:7670/callback"
    assert config.view == "stats" and config.oauth_scope == "stats"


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
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ConfigError, match=message):
            load_config()
        monkeypatch.delenv(name)
