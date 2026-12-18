from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from urbex_mapping.common.config import Settings, get_settings


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for var in ("URBEX_DATA_DIR", "URBEX_LOG_DIR", "URBEX_LOG_LEVEL"):
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


def test_settings_uses_defaults_without_env(clean_env: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None)
    assert settings.data_dir == Path("data")
    assert settings.log_dir == Path("logs")
    assert settings.log_level == "INFO"


def test_settings_reads_prefixed_env_var(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("URBEX_LOG_LEVEL", "DEBUG")
    assert Settings(_env_file=None).log_level == "DEBUG"


def test_settings_rejects_unknown_log_level(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("URBEX_LOG_LEVEL", "VERBOSE")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_rejects_misspelled_key_in_env_file(clean_env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("URBEX_LOG_LEVL=DEBUG\n")
    with pytest.raises(ValidationError):
        Settings(_env_file=env_file)


def test_settings_user_agent_appends_contact_only_when_set(clean_env: pytest.MonkeyPatch) -> None:
    base = Settings(_env_file=None)
    assert base.user_agent == base.http_user_agent
    with_contact = Settings(_env_file=None, http_contact="someone@example.org")
    assert with_contact.user_agent.endswith("contact: someone@example.org")


def test_settings_rejects_request_interval_below_half_a_second(clean_env: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, http_min_interval_s=0.1)


def test_settings_raw_dir_is_under_data_dir(clean_env: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None, data_dir=Path("/x")).raw_dir == Path("/x/raw")


def test_get_settings_returns_cached_instance() -> None:
    assert get_settings() is get_settings()


def test_settings_reject_a_malformed_georef_prior(monkeypatch: pytest.MonkeyPatch, fresh_settings: None) -> None:
    monkeypatch.setenv("URBEX_GEOREF_PRIOR_BBOX", "135.6,34.8,136.0")
    with pytest.raises(ValidationError, match="bbox"):
        Settings(_env_file=None)
