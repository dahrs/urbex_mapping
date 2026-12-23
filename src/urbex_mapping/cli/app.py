"""`urbex` root command and `main()` — the project's only boundary layer (spec §6).

`main()` is the one place allowed to catch broad exceptions: it logs the full traceback to the
log file, then exits non-zero. Each stage's commands live in their own module in this package.
"""

from __future__ import annotations

import logging
import sys

import typer
from pydantic import ValidationError

from urbex_mapping.cli.diff import diff_app
from urbex_mapping.cli.georef import georef_app
from urbex_mapping.cli.retrieve import retrieve_app
from urbex_mapping.cli.understand import understand_app
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.logging import LOG_FILE_NAME, configure_logging

log = logging.getLogger(__name__)

# Tracebacks go to the log file via main(); typer's own pretty-printer would swallow them.
app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False, add_completion=False)
app.add_typer(retrieve_app, name="retrieve")
app.add_typer(understand_app, name="understand")
app.add_typer(georef_app, name="georef")
app.add_typer(diff_app, name="diff")


@app.callback()
def _root() -> None:
    """Find undocumented ruins and lost POIs by aligning historical maps with modern ones."""


@app.command()
def show_config() -> None:
    """Print the resolved settings (env vars + .env + defaults)."""
    for field, value in get_settings().model_dump().items():
        typer.echo(f"{field} = {value}")


def main() -> None:
    try:
        settings = get_settings()
    except ValidationError as exc:
        # Logging can't be set up without valid settings, so stderr is the only channel here.
        typer.echo(f"Invalid configuration (URBEX_* env vars / .env):\n{exc}", err=True)
        sys.exit(2)

    configure_logging(settings)
    try:
        app()
    except Exception:
        log.exception("unhandled error, aborting")
        typer.echo(f"Full traceback in {settings.log_dir / LOG_FILE_NAME}", err=True)
        sys.exit(1)
