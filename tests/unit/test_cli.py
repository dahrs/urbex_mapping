from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from typer.testing import CliRunner

from tests.fakes import KYOTO_LONLAT, FakeFetcher, register_konjaku_catalog, register_tile_chain
from urbex_mapping import cli


def _konjaku_fake(monkeypatch: pytest.MonkeyPatch) -> FakeFetcher:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    monkeypatch.setattr(cli, "build_fetcher", lambda settings: fake)
    return fake


def test_retrieve_konjaku_rejects_unknown_dataset_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    _konjaku_fake(monkeypatch)
    result = CliRunner().invoke(cli.app, ["retrieve", "konjaku", "--dataset", "atlantis"])
    assert result.exit_code == 2
    assert "atlantis" in result.output


def test_retrieve_konjaku_rejects_malformed_bbox() -> None:
    result = CliRunner().invoke(cli.app, ["retrieve", "konjaku", "--bbox", "1,2,3"])
    assert result.exit_code == 2


def test_retrieve_konjaku_dry_run_estimates_without_downloading_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _konjaku_fake(monkeypatch)
    register_tile_chain(fake, "keihansin", "00", KYOTO_LONLAT)

    result = CliRunner().invoke(
        cli.app, ["retrieve", "konjaku", "--dataset", "keihansin", "--bbox", "135.76,35.00,135.78,35.02", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert "1 block(s); up to 256 tile requests" in result.output
    assert not any("/16/" in url for url in fake.requested)


def test_show_config_prints_each_setting() -> None:
    result = CliRunner().invoke(cli.app, ["show-config"])
    assert result.exit_code == 0
    for field in ("data_dir", "log_dir", "log_level"):
        assert f"{field} = " in result.output


def test_main_logs_traceback_and_exits_nonzero_on_unhandled_error(
    monkeypatch: pytest.MonkeyPatch, read_log: Callable[[], str]
) -> None:
    marker = uuid.uuid4().hex

    def _crash() -> None:
        raise RuntimeError(marker)

    monkeypatch.setattr(cli, "app", _crash)
    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 1
    log_text = read_log()
    assert "Traceback" in log_text
    assert marker in log_text


@pytest.mark.usefixtures("fresh_settings")
def test_main_exits_cleanly_on_invalid_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("URBEX_LOG_LEVEL", "LOUD")
    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "Invalid configuration" in stderr
    assert "Traceback" not in stderr


def test_main_lets_normal_exit_through(monkeypatch: pytest.MonkeyPatch) -> None:
    def _exit_ok() -> None:
        raise SystemExit(0)

    monkeypatch.setattr(cli, "app", _exit_ok)
    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 0
