from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import CliRunner

from tests.fakes import FakeGazetteer, store_raw_asset, synthetic_sheet
from urbex_mapping.cli import georef
from urbex_mapping.cli.app import app
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_settings: None) -> Path:
    monkeypatch.setenv("URBEX_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    return tmp_path


def _store_annotated(data_dir: Path) -> str:
    raw = data_dir / "raw"
    asset = store_raw_asset(raw, Image.new("L", (50, 40)), source_ref="test:sheet")
    (raw / MANIFEST_NAME).write_text(asset.model_dump_json() + "\n", encoding="utf-8")
    pois, _ = synthetic_sheet()
    annotation = MapAnnotation(
        source_ref=asset.source_ref,
        asset_content_hash=asset.content_hash,
        page_kind="map",
        legend=[],
        pois=pois,
        annotated_at=datetime(2026, 12, 17, tzinfo=UTC),
        stage_version="understanding@test",
    )
    out = data_dir / "processed" / "understanding"
    out.mkdir(parents=True)
    (out / f"{asset.content_hash}.json").write_text(annotation.model_dump_json(), "utf-8")
    return asset.content_hash


def _fake_gazetteer(monkeypatch: pytest.MonkeyPatch, built: list[str] | None = None) -> FakeGazetteer:
    """Both gazetteers replaced by one fake; `built` records which one the command chose and with what."""
    gazetteer = FakeGazetteer(synthetic_sheet()[1])

    def overpass(*args: Any, **kwargs: Any) -> FakeGazetteer:
        if built is not None:
            built.append("overpass")
        return gazetteer

    def extract(path: Path) -> FakeGazetteer:
        if built is not None:
            built.append(f"extract:{path}")
        return gazetteer

    monkeypatch.setattr(georef, "OsmGazetteer", overpass)
    monkeypatch.setattr(georef, "OsmExtractGazetteer", extract)
    return gazetteer


def test_georef_run_reads_the_configured_extract_by_default(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _store_annotated(data_dir)
    built: list[str] = []
    _fake_gazetteer(monkeypatch, built)
    monkeypatch.setenv("URBEX_OSM_EXTRACT", "kansai-test.osm.pbf")
    get_settings.cache_clear()
    assert CliRunner().invoke(app, ["georef", "run"]).exit_code == 0
    assert built == [f"extract:{data_dir / 'osm' / 'kansai-test.osm.pbf'}"]


def test_georef_run_asks_overpass_when_no_extract_is_configured(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store_annotated(data_dir)
    built: list[str] = []
    _fake_gazetteer(monkeypatch, built)
    monkeypatch.setenv("URBEX_OSM_EXTRACT", "")
    get_settings.cache_clear()
    assert CliRunner().invoke(app, ["georef", "run"]).exit_code == 0
    assert built == ["overpass"]


def test_georef_run_writes_a_georeferenced_map_using_the_configured_prior(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content_hash = _store_annotated(data_dir)
    gazetteer = _fake_gazetteer(monkeypatch)

    result = CliRunner().invoke(app, ["georef", "run"])

    assert result.exit_code == 0, result.output
    assert "1 georeferenced (1 ok), 0 already done, 0 not annotated yet" in result.output
    assert gazetteer.calls == [BBox.parse(get_settings().georef_prior_bbox)]
    path = data_dir / "processed" / "georeference" / f"{content_hash}.json"
    assert GeoreferencedMap.model_validate_json(path.read_text("utf-8")).quality == "ok"

    again = CliRunner().invoke(app, ["georef", "run"])
    assert "0 georeferenced (none), 1 already done" in again.output


def test_georef_run_takes_a_prior_on_the_command_line(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _store_annotated(data_dir)
    gazetteer = _fake_gazetteer(monkeypatch)
    result = CliRunner().invoke(app, ["georef", "run", "--prior", "135.7,34.9,135.9,35.0"])
    assert result.exit_code == 0, result.output
    assert gazetteer.calls == [BBox(135.7, 34.9, 135.9, 35.0)]


@pytest.mark.usefixtures("data_dir")
def test_georef_run_rejects_unknown_source_ref() -> None:
    assert CliRunner().invoke(app, ["georef", "run", "--source-ref", "nope:1"]).exit_code == 2
