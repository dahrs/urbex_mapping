from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from tests.fakes import store_raw_asset
from urbex_mapping.cli.app import app
from urbex_mapping.common.config import get_settings
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME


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
