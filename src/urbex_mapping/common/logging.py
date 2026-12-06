"""Project-wide logging setup: a rotating file under `log_dir`, plus WARNING+ echoed to stderr.

Modules just use `logging.getLogger(__name__)`; only the boundary (`cli.main`) calls
`configure_logging`, after settings have validated. Per spec §6, INFO is for milestones only —
the file should read as a short run history with errors easy to spot, not a per-item trace.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from urbex_mapping.common.config import Settings

LOG_FILE_NAME = "urbex_mapping.log"
_PACKAGE_LOGGER = "urbex_mapping"
_FILE_HANDLER_NAME = "urbex_mapping.file"
_STDERR_HANDLER_NAME = "urbex_mapping.stderr"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_MAX_BYTES = 5_000_000
_BACKUP_COUNT = 3


class _OneLineFormatter(logging.Formatter):
    """Level + message only. The base Formatter appends any traceback regardless of format string."""

    def format(self, record: logging.LogRecord) -> str:
        return f"{record.levelname}: {record.getMessage()}"


def configure_logging(settings: Settings) -> None:
    """Attach the file and stderr handlers to the package logger. Safe to call more than once."""
    package_logger = logging.getLogger(_PACKAGE_LOGGER)
    # Look for our own handler by name: other code (e.g. pytest's capture) may attach handlers first.
    if any(h.get_name() == _FILE_HANDLER_NAME for h in package_logger.handlers):
        return

    settings.log_dir.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(
        settings.log_dir / LOG_FILE_NAME, maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8"
    )
    file_handler.set_name(_FILE_HANDLER_NAME)
    file_handler.setLevel(settings.log_level)
    file_handler.setFormatter(logging.Formatter(_FORMAT))

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.set_name(_STDERR_HANDLER_NAME)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(_OneLineFormatter())

    package_logger.setLevel(settings.log_level)
    package_logger.addHandler(file_handler)
    package_logger.addHandler(stderr_handler)
    # Keep third-party/root handlers from duplicating our lines.
    package_logger.propagate = False
