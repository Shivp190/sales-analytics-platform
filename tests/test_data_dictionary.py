"""Phase 11 checks: the data dictionary is generated, complete, and stays that way.

The document is derived from dbt's artifacts rather than maintained by hand, so
what needs testing is the derivation — and the property that made deriving it
worthwhile: that nothing in the warehouse is undocumented. Without that last
check the generator would happily keep emitting a growing "Undocumented columns"
section that nobody reads.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ingestion.config import REPO_ROOT
from ingestion.quality.data_dictionary import (
    NO_DESCRIPTION,
    build_models,
    render,
)

TARGET_DIR = REPO_ROOT / "warehouse" / "target"


@pytest.fixture(scope="module")
def artifacts() -> Path:
    manifest = TARGET_DIR / "manifest.json"
    catalog = TARGET_DIR / "catalog.json"
    if not manifest.exists() or not catalog.exists():
        pytest.skip("dbt artifacts missing. Run `make docs`.")
    return TARGET_DIR


@pytest.fixture(scope="module")
def models(artifacts: Path):
    return build_models(artifacts)


# --- the derivation works ---------------------------------------------------


def test_every_model_is_picked_up(models) -> None:
    names = {m.name for m in models}
    # One from each layer, so a layer silently disappearing is caught.
    for expected in (
        "stg_orders",
        "snap_customers",
        "int_sales_enriched",
        "fact_sales",
        "kpi_executive_summary",
    ):
        assert expected in names, f"{expected} missing from the dictionary"


def test_models_are_assigned_to_the_right_layer(models) -> None:
    """Layer comes from the directory, not the schema — kpi and marts share one."""
    by_name = {m.name: m for m in models}
    assert by_name["stg_orders"].layer == "staging"
    assert by_name["snap_customers"].layer == "snapshots"
    assert by_name["int_sales_enriched"].layer == "intermediate"
    assert by_name["fact_sales"].layer == "marts"
    assert by_name["kpi_executive_summary"].layer == "kpi"


def test_column_types_come_from_the_catalogue(models) -> None:
    """The YAML does not record types; the catalogue does. That join is the point."""
    fact_sales = next(m for m in models if m.name == "fact_sales")
    quantity = next(c for c in fact_sales.columns if c.name == "quantity")
    assert quantity.data_type, "no type resolved — is the catalogue stale?"


def test_tests_are_attributed_to_their_column(models) -> None:
    fact_sales = next(m for m in models if m.name == "fact_sales")
    order_line_id = next(c for c in fact_sales.columns if c.name == "order_line_id")
    assert any("unique" in t for t in order_line_id.tests)
    assert any("not null" in t for t in order_line_id.tests)


def test_relationship_tests_name_their_target(models) -> None:
    """A bare 'relationships' label would not say what it points at."""
    fact_sales = next(m for m in models if m.name == "fact_sales")
    customer_key = next(c for c in fact_sales.columns if c.name == "customer_key")
    assert any("dim_customer" in t for t in customer_key.tests), customer_key.tests


def test_disabled_tests_are_not_listed(models, artifacts: Path) -> None:
    """Distribution checks switch off below half scale; the dictionary must agree."""
    manifest = json.loads((artifacts / "manifest.json").read_text(encoding="utf-8"))
    disabled = {
        node["name"]
        for node in manifest.get("nodes", {}).values()
        if node.get("resource_type") == "test" and not node.get("config", {}).get("enabled", True)
    }
    listed = {t for m in models for c in m.columns for t in c.tests}
    assert not (disabled & listed)


def test_render_produces_a_row_per_column(models) -> None:
    document = render(models)
    fact_sales = next(m for m in models if m.name == "fact_sales")
    for column in fact_sales.columns:
        assert f"`{column.name}`" in document


def test_pipes_in_descriptions_do_not_break_the_table(models) -> None:
    """A description containing | would split a markdown row into nonsense."""
    document = render(models)
    for line in document.splitlines():
        if line.startswith("| `") and line.endswith(" |"):
            # Four columns means five pipes, unless an escaped one slipped through.
            assert line.count("|") - line.count("\\|") == 5, line


# --- the warehouse stays documented -----------------------------------------


def test_no_column_is_undocumented(models) -> None:
    """CLAUDE.md requires a description on every column. This is that rule, enforced.

    If this fails, add the description to the model's YAML — not to the
    generated document, which is overwritten.
    """
    gaps = {m.name: m.undocumented_columns for m in models if m.undocumented_columns}
    assert not gaps, f"undocumented columns: {gaps}"


def test_no_model_is_undescribed(models) -> None:
    gaps = [m.name for m in models if m.is_undocumented]
    assert not gaps, f"models with no description: {gaps}"


def test_the_committed_dictionary_is_current(models) -> None:
    """The file in git must match what the generator produces now.

    Only the body is compared: the header carries a timestamp, which would
    differ on every run and make this fail for no reason.
    """
    committed = (REPO_ROOT / "docs" / "data_dictionary.md").read_text(encoding="utf-8")
    regenerated = render(models)

    def body(text: str) -> str:
        marker = "## Contents"
        return text[text.index(marker) :] if marker in text else text

    assert body(committed) == body(regenerated), (
        "docs/data_dictionary.md is stale — run `make data-dictionary`"
    )


def test_the_placeholder_never_reaches_the_document(models) -> None:
    """Belt and braces: the two tests above should make this unreachable."""
    assert NO_DESCRIPTION not in render(models)
