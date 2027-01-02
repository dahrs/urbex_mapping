"""Environment-driven settings, validated once at startup (spec §6)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from urbex_mapping.common.claude_cli import Effort
from urbex_mapping.common.geo import BBox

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
    # A pass that missed a place gets one more look at that spot: ~200 places a sheet were seen by one pass
    # only (spike 09). One call per tile and pass with such places, plus judging the newly accepted ones.
    understanding_recheck: bool = True
    # Stage 4 also checks GSI's map symbols (temples, shrines, schools, ...): OSM misses much of the countryside
    # (spike 11). ~550 vector tiles (~25 MB, ~10 min) a sheet the first time, cached under processed/diff/gsi_cache.
    diff_gsi: bool = True
    # Before listing a place as lost, stage 4 checks its symbol on the old sheet: 28 of 40 listed places were stage 2
    # misreads (spike 13), the check drops ~25 of 26 of them (spike 14). One call per listed place (~20 a sheet).
    diff_symbol_check: bool = True

    # Stanford sheets: IIIF width fetched (half the ~14,600 px scan keeps names ~20–30 px, spike 04) and the
    # model that transcribes each sheet's printed date note (one call per sheet, cached).
    stanford_width_px: int = Field(default=7320, ge=1000)
    stanford_dating_model: str = "opus"

    # Stage 3's prior: where the maps lie, as "west,south,east,north"; only OSM features inside it can anchor
    # a sheet. The 10 pilot Stanford sheets + ~5 km (the first Kyoto-only box left the Osaka/Nara sheets
    # mostly outside: 3 failed, 2026-12-22). A ~35 km box worked as well as printed corners (spike 07).
    georef_prior_bbox: str = "135.45,34.70,136.06,35.22"
    # Stage 3's OpenStreetMap data: a Geofabrik extract file in `<data_dir>/osm/` (README, stage 3), or ""
    # to ask the public Overpass API live instead (often at capacity: 2026-12-17 to 12-22).
    osm_extract: str = "kansai-261221.osm.pbf"
    # Overpass queries take up to ~3 min on a busy server.
    osm_timeout_s: float = Field(default=300.0, gt=0)

    @field_validator("georef_prior_bbox")
    @classmethod
    def _parseable_bbox(cls, value: str) -> str:
        BBox.parse(value)  # raises ValueError on a malformed box
        return value

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def osm_extract_path(self) -> Path | None:
        return self.data_dir / "osm" / self.osm_extract if self.osm_extract else None

    @property
    def user_agent(self) -> str:
        if self.http_contact:
            return f"{self.http_user_agent} contact: {self.http_contact}"
        return self.http_user_agent


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
