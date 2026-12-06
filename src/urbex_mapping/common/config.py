"""Environment-driven settings, validated once at startup (spec §6)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """All external config. Each field is overridable via an `URBEX_<FIELD>` env var or `.env`."""

    model_config = SettingsConfigDict(env_prefix="URBEX_", env_file=".env", extra="forbid")

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    log_level: LogLevel = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
