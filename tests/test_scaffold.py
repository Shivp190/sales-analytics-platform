"""Smoke tests for the Phase 0 scaffold."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from ingestion import __version__
from ingestion.cli import app
from ingestion.config import REPO_ROOT, Settings

runner = CliRunner()


def test_version_command_reports_package_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_settings_load_with_defaults() -> None:
    settings = Settings.from_env()
    assert settings.postgres.port > 0
    assert settings.raw_data_dir.is_absolute()
    assert settings.fx_api_base_url.startswith("http")


def test_config_command_never_prints_the_password() -> None:
    settings = Settings.from_env()
    result = runner.invoke(app, ["config"])
    assert result.exit_code == 0
    if settings.postgres.password:
        assert settings.postgres.password not in result.stdout


def test_expected_directories_exist() -> None:
    expected = [
        "ingestion/generate",
        "ingestion/extract",
        "ingestion/load",
        "warehouse",
        "tests",
        "bi/powerbi",
        "docs/adr",
        "data/raw",
    ]
    missing = [path for path in expected if not (REPO_ROOT / path).is_dir()]
    assert missing == []


def test_env_example_is_committed_and_env_is_not_tracked() -> None:
    assert (REPO_ROOT / ".env.example").is_file()
    gitignore = Path(REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
