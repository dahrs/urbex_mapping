from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.fakes import FakeGazetteer, store_annotated, synthetic_sheet
from urbex_mapping.cli import georef
from urbex_mapping.cli.app import app
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap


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
    store_annotated(data_dir)
    built: list[str] = []
    _fake_gazetteer(monkeypatch, built)
    monkeypatch.setenv("URBEX_OSM_EXTRACT", "kansai-test.osm.pbf")
    get_settings.cache_clear()
    assert CliRunner().invoke(app, ["georef", "run"]).exit_code == 0
    assert built == [f"extract:{data_dir / 'osm' / 'kansai-test.osm.pbf'}"]


def test_georef_run_asks_overpass_when_no_extract_is_configured(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_annotated(data_dir)
    built: list[str] = []
    _fake_gazetteer(monkeypatch, built)
    monkeypatch.setenv("URBEX_OSM_EXTRACT", "")
    get_settings.cache_clear()
    assert CliRunner().invoke(app, ["georef", "run"]).exit_code == 0
    assert built == ["overpass"]


def test_georef_run_writes_a_georeferenced_map_using_the_configured_prior(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content_hash = store_annotated(data_dir)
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
    store_annotated(data_dir)
    gazetteer = _fake_gazetteer(monkeypatch)
    result = CliRunner().invoke(app, ["georef", "run", "--prior", "135.7,34.9,135.9,35.0"])
    assert result.exit_code == 0, result.output
    assert gazetteer.calls == [BBox(135.7, 34.9, 135.9, 35.0)]


@pytest.mark.usefixtures("data_dir")
def test_georef_run_rejects_unknown_source_ref() -> None:
    assert CliRunner().invoke(app, ["georef", "run", "--source-ref", "nope:1"]).exit_code == 2
