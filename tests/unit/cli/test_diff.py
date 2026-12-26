from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fakes import FakeGazetteer, store_annotated, synthetic_sheet
from urbex_mapping.cli import diff, georef
from urbex_mapping.cli.app import app


def test_diff_run_compares_each_placed_map_and_writes_the_review_page(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content_hash = store_annotated(data_dir)
    for stage in (georef, diff):
        monkeypatch.setattr(stage, "OsmExtractGazetteer", lambda path: FakeGazetteer(synthetic_sheet()[1]))
    monkeypatch.setattr(diff, "GsiGazetteer", lambda fetcher, cache_dir: FakeGazetteer([]))
    assert CliRunner().invoke(app, ["georef", "run"]).exit_code == 0

    result = CliRunner().invoke(app, ["diff", "run"])

    assert result.exit_code == 0, result.output
    assert "1 diffed" in result.output and "index.html" in result.output
    assert (data_dir / "processed" / "diff" / f"{content_hash}.json").exists()
    assert "0 diffed" in CliRunner().invoke(app, ["diff", "run"]).output


def test_diff_run_without_a_matching_asset_is_a_usage_error(data_dir: Path) -> None:
    assert CliRunner().invoke(app, ["diff", "run", "--source", "nope"]).exit_code == 2
