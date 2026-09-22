"""Environment-driven configuration shared by the ingestion package.

Values come from the process environment, seeded from a local ``.env`` file
(never committed). See ``.env.example`` for the full set of supported keys.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(REPO_ROOT / ".env")


def _env(key: str, default: str) -> str:
    value = os.getenv(key)
    return default if value is None or value == "" else value


@dataclass(frozen=True)
class PostgresSettings:
    """Connection settings for the analytics database."""

    host: str
    port: int
    database: str
    user: str
    password: str

    @classmethod
    def from_env(cls) -> PostgresSettings:
        return cls(
            host=_env("POSTGRES_HOST", "localhost"),
            port=int(_env("POSTGRES_PORT", "5433")),
            database=_env("POSTGRES_DB", "sales_analytics"),
            user=_env("POSTGRES_USER", "analytics"),
            password=_env("POSTGRES_PASSWORD", ""),
        )

    @property
    def dsn(self) -> str:
        return f"postgresql://{self.user}:{self.password}@{self.host}:{self.port}/{self.database}"


@dataclass(frozen=True)
class Settings:
    """Top-level ingestion settings."""

    postgres: PostgresSettings
    raw_data_dir: Path
    generator_seed: int
    generator_scale: float
    fx_api_base_url: str
    fx_base_currency: str
    log_level: str

    @classmethod
    def from_env(cls) -> Settings:
        raw_dir = Path(_env("DATA_RAW_DIR", "data/raw"))
        if not raw_dir.is_absolute():
            raw_dir = REPO_ROOT / raw_dir
        return cls(
            postgres=PostgresSettings.from_env(),
            raw_data_dir=raw_dir,
            generator_seed=int(_env("GENERATOR_SEED", "42")),
            generator_scale=float(_env("GENERATOR_SCALE", "1.0")),
            fx_api_base_url=_env("FX_API_BASE_URL", "https://api.frankfurter.app"),
            fx_base_currency=_env("FX_BASE_CURRENCY", "USD"),
            log_level=_env("LOG_LEVEL", "INFO").upper(),
        )
