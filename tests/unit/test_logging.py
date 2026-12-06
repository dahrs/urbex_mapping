from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

from urbex_mapping.common.config import Settings, get_settings
from urbex_mapping.common.logging import configure_logging


def _own_handlers() -> list[logging.Handler]:
    # pytest attaches its own capture handlers to the logger too; only count ours.
    return [h for h in logging.getLogger("urbex_mapping").handlers if (h.get_name() or "").startswith("urbex_mapping.")]


def test_configure_logging_writes_info_to_log_file(read_log: Callable[[], str]) -> None:
    marker = uuid.uuid4().hex
    logging.getLogger("urbex_mapping.test").info("milestone %s", marker)
    assert marker in read_log()


def test_configure_logging_drops_debug_at_default_level(read_log: Callable[[], str]) -> None:
    marker = uuid.uuid4().hex
    logging.getLogger("urbex_mapping.test").debug("noise %s", marker)
    assert marker not in read_log()


def test_configure_logging_does_not_duplicate_handlers_on_repeat_calls() -> None:
    configure_logging(get_settings())
    configure_logging(get_settings())
    assert sorted(h.get_name() for h in _own_handlers()) == ["urbex_mapping.file", "urbex_mapping.stderr"]


def test_configure_logging_configures_even_if_foreign_handler_attached_first(tmp_path: Path) -> None:
    package_logger = logging.getLogger("urbex_mapping")
    saved = package_logger.handlers[:]
    package_logger.handlers = [logging.NullHandler()]
    try:
        configure_logging(Settings(_env_file=None, log_dir=tmp_path))
        assert len(_own_handlers()) == 2
    finally:
        for handler in _own_handlers():
            handler.close()
        package_logger.handlers = saved


def test_configure_logging_stderr_output_omits_traceback() -> None:
    stderr_handler = next(h for h in _own_handlers() if h.get_name() == "urbex_mapping.stderr")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.LogRecord("urbex_mapping.test", logging.ERROR, __file__, 0, "failed", None, sys.exc_info())

    assert stderr_handler.format(record) == "ERROR: failed"
