from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import CliRunner

from tests.fakes import FakeLlm, store_raw_asset
from urbex_mapping.cli import understand
from urbex_mapping.cli.app import app
from urbex_mapping.common.config import get_settings
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, RawMapAsset


@pytest.fixture
def raw_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_settings: None) -> Path:
    """An empty raw dir that the CLI's settings point at for this test only."""
    monkeypatch.setenv("URBEX_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    directory = get_settings().raw_dir
    directory.mkdir()
    return directory


def test_understand_run_dry_run_counts_calls_without_calling(raw_dir: Path) -> None:
    asset = store_raw_asset(raw_dir, Image.new("L", (2000, 900)), source_ref="test:1:2", page_index=2)
    (raw_dir / MANIFEST_NAME).write_text(asset.model_dump_json() + "\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["understand", "run", "--dry-run"])

    assert result.exit_code == 0, result.output
    # 2000 px wide: 3 crops in pass 0 (0, 864, 976) and 3 in pass 1 (0, 432, 976); 1 row each.
    assert "1 asset(s): up to 6 crop call(s) + 1 page-kind call(s)" in result.output


@pytest.mark.usefixtures("raw_dir")
def test_understand_run_rejects_unknown_source_ref() -> None:
    result = CliRunner().invoke(app, ["understand", "run", "--source-ref", "nope:1"])
    assert result.exit_code == 2


def _store(raw_dir: Path, size: tuple[int, int] = (2000, 500)) -> RawMapAsset:
    asset = store_raw_asset(raw_dir, Image.new("L", size, 255), source_ref="test:1")
    (raw_dir / MANIFEST_NAME).write_text(asset.model_dump_json() + "\n", encoding="utf-8")
    return asset


def test_understand_run_dry_run_counts_judge_calls(raw_dir: Path) -> None:
    _store(raw_dir)
    result = CliRunner().invoke(app, ["understand", "run", "--dry-run"])
    assert result.exit_code == 0, result.output
    # the judge votes twice per tile of the first grid (3 tiles)
    assert "up to 6 crop call(s) + 0 page-kind call(s) + up to 6 judge call(s)" in result.output


def test_understand_run_dry_run_without_judge(raw_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _store(raw_dir)
    monkeypatch.setenv("URBEX_UNDERSTANDING_JUDGE", "false")
    get_settings.cache_clear()
    result = CliRunner().invoke(app, ["understand", "run", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "judge" not in result.output


def test_understand_run_judges_with_the_configured_tie_breaker(raw_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asset = _store(raw_dir, size=(300, 200))  # one crop per pass
    made: list[str] = []

    def respond(text: str, images: Sequence[bytes]) -> str:
        if "numbered red circles" in text:
            return json.dumps({"decisions": [{"n": 1, "choice": "A", "doubtful": []}]})
        return json.dumps({"pois": [{"x": 40, "y": 30, "chars": ["某", "寺"], "label": "某寺", "category": "temple"}]})

    def fake_client(name: str, **_: Any) -> FakeLlm:
        made.append(name)
        return FakeLlm(respond, model=name)

    monkeypatch.setattr(understand, "ClaudeCli", fake_client)
    monkeypatch.setenv("URBEX_LLM_TIE_BREAKER_MODEL", "haiku")
    get_settings.cache_clear()
    result = CliRunner().invoke(app, ["understand", "run", "--model", "opus"])

    assert result.exit_code == 0, result.output
    assert made == ["opus", "haiku"]
    out = get_settings().processed_dir / "understanding" / f"{asset.content_hash}.json"
    annotation = MapAnnotation.model_validate_json(out.read_text(encoding="utf-8"))
    assert "/judge:opus+haiku/votes:2" in annotation.stage_version
    assert [p.label_text for p in annotation.pois] == ["某寺"]


def test_next_time_is_today_if_ahead_else_tomorrow() -> None:
    from datetime import datetime

    now = datetime(2026, 12, 17, 22, 30)
    assert understand.next_time("23:00", now) == datetime(2026, 12, 17, 23, 0)
    assert understand.next_time("07:00", now) == datetime(2026, 12, 18, 7, 0)


@pytest.mark.usefixtures("raw_dir")
def test_understand_run_rejects_a_malformed_until() -> None:
    _store(get_settings().raw_dir)
    result = CliRunner().invoke(app, ["understand", "run", "--until", "7am"])
    assert result.exit_code == 2
    assert "HH:MM" in result.output


def test_understand_run_stops_cleanly_at_the_deadline(raw_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from urbex_mapping.common.claude_cli import DeadlineReached

    _store(raw_dir)

    def stop(*args: Any, **kwargs: Any) -> None:
        raise DeadlineReached("stopping before 2026-12-18 07:00")

    monkeypatch.setattr(understand, "annotate_assets", stop)
    result = CliRunner().invoke(app, ["understand", "run", "--until", "07:00"])
    assert result.exit_code == 0, result.output
    assert "Stopped at 07:00" in result.output and "resume" in result.output
