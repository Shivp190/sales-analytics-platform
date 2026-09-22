"""Shared pytest fixtures."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import pandas as pd
import psycopg
import pytest

from ingestion.config import REPO_ROOT, PostgresSettings, Settings
from ingestion.generate import generate_dataset
from ingestion.generate.config import GeneratorConfig
from ingestion.generate.dirty import Injection

# The generator runs in ~2.5s at full scale, but the suite generates several
# variants (repeat, other seed, double scale, late batch), so the fixtures use a
# reduced scale. It stays large enough for the statistical assertions -- YoY
# growth and cohort retention need real volume to be stable.
TEST_SCALE = 0.25


def _connect_or_skip(settings: PostgresSettings) -> psycopg.Connection:
    try:
        return psycopg.connect(settings.dsn, connect_timeout=3)
    except psycopg.OperationalError as exc:  # pragma: no cover - environment dependent
        pytest.skip(
            f"Postgres unavailable at {settings.host}:{settings.port} ({exc}). Run `make up`."
        )


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings.from_env()


@pytest.fixture(scope="session")
def owner_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    """Connection as the owning role used by ingestion and dbt."""
    conn = _connect_or_skip(settings.postgres)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="session")
def bi_reader_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    """Connection as the read-only role Power BI uses."""
    conn = _connect_or_skip(settings.bi_reader_postgres)
    try:
        yield conn
    finally:
        conn.close()


# --- generator fixtures -----------------------------------------------------


@dataclass
class GeneratedDataset:
    """One generated dataset on disk, with lazy access to its files."""

    dir: Path
    config: GeneratorConfig

    @cached_property
    def _frames(self) -> dict[str, pd.DataFrame]:
        return {
            path.stem: pd.read_csv(path, keep_default_na=True)
            for path in sorted(self.dir.glob("*.csv"))
        }

    def frame(self, name: str) -> pd.DataFrame:
        return self._frames[name]

    @cached_property
    def manifest(self) -> dict:
        return json.loads((self.dir / "_injection_manifest.json").read_text(encoding="utf-8"))

    @cached_property
    def summary(self) -> dict:
        return json.loads((self.dir / "_generation_summary.json").read_text(encoding="utf-8"))

    def injection(self, issue_key: str) -> Injection:
        for raw in self.manifest["injections"]:
            if raw["issue_key"] == issue_key:
                return Injection(**raw)
        raise KeyError(issue_key)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def generate_into(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Path]:
    """Generate a dataset into a named temp directory and return its path."""

    def _generate(
        name: str,
        *,
        seed: int = 42,
        scale: float = TEST_SCALE,
        late_batch: bool = False,
        n_customers: int | None = None,
        n_products: int | None = None,
    ) -> Path:
        target = tmp_path_factory.mktemp(name)
        generate_dataset(
            GeneratorConfig(
                seed=seed,
                scale=scale,
                output_dir=target,
                late_batch=late_batch,
                n_customers_override=n_customers,
                n_products_override=n_products,
            )
        )
        return target

    return _generate


@pytest.fixture(scope="session")
def dataset(generate_into: Callable[..., Path]) -> GeneratedDataset:
    """The primary dataset every Phase 2 test reads."""
    target = generate_into("dataset")
    return GeneratedDataset(dir=target, config=GeneratorConfig(seed=42, scale=TEST_SCALE))


@pytest.fixture(scope="session")
def full_dataset(generate_into: Callable[..., Path]) -> GeneratedDataset:
    """A dataset at shipping scale.

    The statistical assertions -- YoY growth, seasonality, cohort retention,
    category return rates -- are only stable at production volume. At a reduced
    scale the year-over-year ratio in particular swings several points on
    sampling noise alone, so those tests use this fixture rather than a widened
    tolerance.
    """
    target = generate_into("full", scale=1.0)
    return GeneratedDataset(dir=target, config=GeneratorConfig(seed=42, scale=1.0))
