from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fakes import FIXTURES, KYOTO_LONLAT, FakeFetcher, register_konjaku_catalog, register_tile_chain
from urbex_mapping.cli import retrieve
from urbex_mapping.cli.app import app
from urbex_mapping.retrieval.sites.stanford import INDEX_URL


def _konjaku_fake(monkeypatch: pytest.MonkeyPatch) -> FakeFetcher:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    monkeypatch.setattr(retrieve, "build_fetcher", lambda settings: fake)
    return fake


def test_retrieve_konjaku_rejects_unknown_dataset_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    _konjaku_fake(monkeypatch)
    result = CliRunner().invoke(app, ["retrieve", "konjaku", "--dataset", "atlantis"])
    assert result.exit_code == 2
    assert "atlantis" in result.output


def test_retrieve_konjaku_rejects_malformed_bbox() -> None:
    result = CliRunner().invoke(app, ["retrieve", "konjaku", "--bbox", "1,2,3"])
    assert result.exit_code == 2


def test_retrieve_konjaku_dry_run_estimates_without_downloading_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _konjaku_fake(monkeypatch)
    register_tile_chain(fake, "keihansin", "00", KYOTO_LONLAT)

    result = CliRunner().invoke(
        app, ["retrieve", "konjaku", "--dataset", "keihansin", "--bbox", "135.76,35.00,135.78,35.02", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert "1 block(s); up to 256 tile requests" in result.output
    assert not any("/16/" in url for url in fake.requested)


def test_retrieve_stanford_dry_run_lists_sheets_from_the_index_without_dating(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fresh_settings: None
) -> None:
    monkeypatch.setenv("URBEX_DATA_DIR", str(tmp_path))
    fake = FakeFetcher()
    fake.add(
        INDEX_URL.format(druid="vg110sk2602"),
        (FIXTURES / "retrieval" / "stanford" / "index_map_three_sheets.geojson").read_bytes(),
        "application/json",
    )
    monkeypatch.setattr(retrieve, "build_fetcher", lambda settings: fake)

    result = CliRunner().invoke(app, ["retrieve", "stanford", "--bbox", "135.6,34.8,136.0,35.15", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "1 scanned sheet(s) in the area, 0 already dated; up to 1 dating call(s) and ~9 MB" in result.output
    assert "xk687yp0207  京都近傍 7" in result.output
    assert fake.requested == [INDEX_URL.format(druid="vg110sk2602")]  # no manifest, margin or image
