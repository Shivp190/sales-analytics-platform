"""Typer entrypoint for the ingestion pipeline.

* ``generate`` — Phase 2, deterministic synthetic CSVs
* ``ingest``   — Phase 3, CSV + FX loading into the ``raw`` schema
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer

from ingestion import __version__
from ingestion.config import Settings

app = typer.Typer(
    add_completion=False,
    help="Sales analytics ingestion pipeline.",
    no_args_is_help=True,
)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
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


@app.command()
def generate(
    scale: float | None = typer.Option(
        None, "--scale", help="Row-count multiplier. 1.0 is ~8k customers / ~60k orders."
    ),
    seed: int | None = typer.Option(
        None, "--seed", help="Random seed. The same seed produces byte-identical files."
    ),
    out: Path | None = typer.Option(
        None, "--out", help="Output directory for the CSVs. Defaults to DATA_RAW_DIR."
    ),
    late_batch: bool = typer.Option(
        False,
        "--late-batch",
        help="Withhold a slice of orders into orders_late.csv / order_lines_late.csv.",
    ),
    force: bool = typer.Option(
        False, "--force", help="Overwrite an output directory that already holds CSVs."
    ),
) -> None:
    """Generate the synthetic dataset as CSVs."""
    # Imported here so `ingest version` stays fast and dependency-light.
    from ingestion.generate import generate_dataset
    from ingestion.generate.config import GeneratorConfig

    settings = Settings.from_env()
    _configure_logging(settings.log_level)

    output_dir = out or settings.raw_data_dir
    existing = sorted(output_dir.glob("*.csv")) if output_dir.exists() else []
    if existing and not force:
        typer.secho(
            f"{output_dir} already contains {len(existing)} CSV file(s). "
            "Pass --force to overwrite.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    generator_config = GeneratorConfig(
        seed=settings.generator_seed if seed is None else seed,
        scale=settings.generator_scale if scale is None else scale,
        output_dir=output_dir,
        late_batch=late_batch,
    )
    result = generate_dataset(generator_config)

    typer.echo("")
    typer.echo(f"{'table':<24}{'rows':>10}")
    typer.echo("-" * 34)
    for name, count in result.row_counts.items():
        typer.echo(f"{name:<24}{count:>10,}")
    typer.echo("-" * 34)
    typer.echo(f"{'total':<24}{sum(result.row_counts.values()):>10,}")
    typer.echo("")
    manifest = result.manifest
    typer.echo(
        f"injected {manifest.total_rows_affected:,} defective rows "
        f"({manifest.share_of_all_rows:.2%}) across "
        f"{len(manifest.injections)} documented issues"
    )
    typer.echo(f"wrote {len(result.paths)} CSVs to {output_dir} in {result.elapsed_seconds:.2f}s")


if __name__ == "__main__":
    app()
