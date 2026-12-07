from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from typer.testing import CliRunner

from urbex_mapping.cli import app as cli_app


def test_show_config_prints_each_setting() -> None:
    result = CliRunner().invoke(cli_app.app, ["show-config"])
    assert result.exit_code == 0
    for field in ("data_dir", "log_dir", "log_level"):
        assert f"{field} = " in result.output


def test_main_logs_traceback_and_exits_nonzero_on_unhandled_error(
    monkeypatch: pytest.MonkeyPatch, read_log: Callable[[], str]
) -> None:
    marker = uuid.uuid4().hex

    def _crash() -> None:
        raise RuntimeError(marker)

    monkeypatch.setattr(cli_app, "app", _crash)
    with pytest.raises(SystemExit) as exc_info:
        cli_app.main()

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
        cli_app.main()

    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "Invalid configuration" in stderr
    assert "Traceback" not in stderr


def test_main_lets_normal_exit_through(monkeypatch: pytest.MonkeyPatch) -> None:
    def _exit_ok() -> None:
        raise SystemExit(0)

    monkeypatch.setattr(cli_app, "app", _exit_ok)
    with pytest.raises(SystemExit) as exc_info:
        cli_app.main()

    assert exc_info.value.code == 0
