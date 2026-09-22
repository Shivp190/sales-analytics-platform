"""Typer entrypoint for the ingestion pipeline.

Sub-commands are filled in by later phases:

* ``generate`` — Phase 2, deterministic synthetic CSVs
* ``ingest``   — Phase 3, CSV + FX loading into the ``raw`` schema
"""

from __future__ import annotations

import typer

from ingestion import __version__
from ingestion.config import Settings

app = typer.Typer(
    add_completion=False,
    help="Sales analytics ingestion pipeline.",
    no_args_is_help=True,
)


@app.command()
def version() -> None:
    """Print the ingestion package version."""
    typer.echo(__version__)


@app.command()
def config() -> None:
    """Show the resolved configuration (password redacted)."""
    settings = Settings.from_env()
    typer.echo(
        f"postgres      : {settings.postgres.user}@{settings.postgres.host}:"
        f"{settings.postgres.port}/{settings.postgres.database}"
    )
    typer.echo(f"raw data dir  : {settings.raw_data_dir}")
    typer.echo(f"seed / scale  : {settings.generator_seed} / {settings.generator_scale}")
    typer.echo(f"fx api        : {settings.fx_api_base_url} (base {settings.fx_base_currency})")
    typer.echo(f"log level     : {settings.log_level}")


if __name__ == "__main__":
    app()
