"""Environment-driven settings, validated once at startup (spec §6)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from urbex_mapping.common.claude_cli import Effort

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """All external config. Each field is overridable via an `URBEX_<FIELD>` env var or `.env`."""

    model_config = SettingsConfigDict(env_prefix="URBEX_", env_file=".env", extra="forbid")

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    log_level: LogLevel = "INFO"

    http_user_agent: str = "urbex_mapping/0.1 (personal non-commercial research)"
    # Optional contact appended to the user-agent; set it yourself in .env, never hardcode it.
    http_contact: str | None = None
    http_min_interval_s: float = Field(default=1.0, ge=0.5)
    http_timeout_s: float = Field(default=30.0, gt=0)

    # Army survey maps were deliberately falsified from ~1937 (docs/ROADMAP.md §6.1).
    max_edition_year: int = 1936

    # Stage 2 LLM via the `claude` CLI (ROADMAP §8). Model is any alias the CLI accepts.
    llm_model: str = "opus"
    # Reasoning budget (`claude --effort`). Medium read old labels best over 3 runs; low reverses
    # right-to-left text inconsistently, high "corrects" labels and is 2-3x slower (spike 02).
    llm_effort: Effort | None = "medium"
    llm_timeout_s: float = Field(default=900.0, gt=0)
    llm_usage_limit_wait_s: float = Field(default=3600.0, gt=0)
    # Independent crop-grid passes per map; confidence = share of passes that found a POI (spec §2).
    understanding_passes: int = Field(default=2, ge=1)
    # The judge re-checks each name's draft readings and breaks splits with a second model; it
    # removed confident misreadings (3 → 0) at ~2× stage 2's calls (spike 06).
    understanding_judge: bool = True
    llm_tie_breaker_model: str = "sonnet"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def user_agent(self) -> str:
        if self.http_contact:
            return f"{self.http_user_agent} contact: {self.http_contact}"
        return self.http_user_agent


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
