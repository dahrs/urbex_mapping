from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.logging import LOG_FILE_NAME, configure_logging


@pytest.fixture(autouse=True, scope="session")
def _session_dirs(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Point logs/data at a pytest-managed temp dir (auto-pruned), so tests never touch the real ones."""
    session_dir = tmp_path_factory.mktemp("urbex")
    os.environ["URBEX_LOG_DIR"] = str(session_dir / "logs")
    os.environ["URBEX_DATA_DIR"] = str(session_dir / "data")
    get_settings.cache_clear()
    configure_logging(get_settings())


@pytest.fixture
def fresh_settings() -> Iterator[None]:
    """Drop the cached Settings before and after a test that changes URBEX_* env vars."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def read_log() -> Callable[[], str]:
    """Return a function that flushes the package's handlers and reads the session log file."""

    def _read() -> str:
        for handler in logging.getLogger("urbex_mapping").handlers:
            handler.flush()
        return (get_settings().log_dir / LOG_FILE_NAME).read_text(encoding="utf-8")

    return _read


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh_settings: None) -> Path:
    """A fresh URBEX_DATA_DIR for a CLI test."""
    monkeypatch.setenv("URBEX_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    return tmp_path
