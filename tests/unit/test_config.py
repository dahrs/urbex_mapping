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


def test_get_settings_returns_cached_instance() -> None:
    assert get_settings() is get_settings()
