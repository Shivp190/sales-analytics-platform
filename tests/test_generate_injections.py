"""Phase 2 checks on the deliberate data-quality defects.

Every defect the generator injects must be present in the output and must match
the manifest exactly — the manifest is what Phase 4 reconciles rejected-row
counts against, so a drift between the two would silently weaken that check.
"""

from __future__ import annotations

import pandas as pd
import pytest

from ingestion.generate import generate_dataset
from ingestion.generate.config import GeneratorConfig

EXPECTED_ISSUE_KEYS = {
    "duplicate_order_line",
    "customer_text_casing",
    "null_email",
    "negative_quantity",
    "orphan_product_id",
    "product_text_casing",
    "late_arriving_order",
}


def test_manifest_covers_every_planned_issue(dataset) -> None:
    keys = {i["issue_key"] for i in dataset.manifest["injections"]}
    assert keys == EXPECTED_ISSUE_KEYS


def test_total_injected_volume_is_one_to_two_percent(dataset) -> None:
    share = dataset.manifest["share_of_all_rows"]
    assert 0.01 <= share <= 0.02, f"injected {share:.2%} of rows, expected 1-2%"


def test_manifest_row_counts_match_the_recorded_ids(dataset) -> None:
    for injection in dataset.manifest["injections"]:
        assert injection["row_count"] == len(injection["affected_ids"]), injection["issue_key"]


def test_manifest_table_counts_match_the_files(dataset) -> None:
    for table, count in dataset.manifest["table_row_counts"].items():
        assert len(dataset.frame(table)) == count, table


# --- each defect is actually present ---------------------------------------


def test_duplicate_order_lines_exist_and_match_the_manifest(dataset) -> None:
    lines = dataset.frame("order_lines")
    duplicated = lines.loc[lines["order_line_id"].duplicated(), "order_line_id"]
    expected = dataset.injection("duplicate_order_line")
    assert len(duplicated) == expected.row_count
    assert set(duplicated) == set(expected.affected_ids)


def test_negative_quantities_exist_and_match_the_manifest(dataset) -> None:
    lines = dataset.frame("order_lines")
    negative = lines.loc[lines["quantity"] < 0, "order_line_id"]
    expected = dataset.injection("negative_quantity")
    # A negative row that was also duplicated would appear twice.
    assert set(negative) == set(expected.affected_ids)


def test_orphan_product_ids_exist_and_match_the_manifest(dataset) -> None:
    lines = dataset.frame("order_lines")
    known = set(dataset.frame("products")["product_id"])
    orphaned = lines.loc[~lines["product_id"].isin(known), "order_line_id"]
    expected = dataset.injection("orphan_product_id")
    assert set(orphaned) == set(expected.affected_ids)


def test_null_emails_exist_and_match_the_manifest(dataset) -> None:
    customers = dataset.frame("customers")
    blank = customers.loc[customers["email"].isna(), "customer_id"]
    expected = dataset.injection("null_email")
    assert len(blank) == expected.row_count
    assert set(blank) == set(expected.affected_ids)


def test_customer_text_needs_normalising(dataset) -> None:
    customers = dataset.frame("customers")
    expected = dataset.injection("customer_text_casing")
    affected = customers.loc[customers["customer_id"].isin(expected.affected_ids)]
    email = affected["email"].fillna("")
    assert (email != email.str.strip()).any()
    assert (email.str.strip() != email.str.strip().str.lower()).any()


def test_product_text_needs_normalising(dataset) -> None:
    products = dataset.frame("products")
    expected = dataset.injection("product_text_casing")
    affected = products.loc[products["product_id"].isin(expected.affected_ids)]
    assert len(affected) == expected.row_count
    category = affected["category"]
    assert (category != category.str.strip()).any()


def test_product_casing_would_fragment_categories_before_cleaning(dataset) -> None:
    """The point of the defect: raw category values outnumber the real five."""
    raw_categories = set(dataset.frame("products")["category"])
    cleaned = {c.strip().lower() for c in raw_categories}
    assert len(raw_categories) > len(cleaned)


def test_late_arriving_orders_exist_and_match_the_manifest(dataset) -> None:
    orders = dataset.frame("orders")
    lag_days = (
        pd.to_datetime(orders["record_created_at"]) - pd.to_datetime(orders["order_date"])
    ).dt.days
    late = orders.loc[lag_days > 30, "order_id"]
    expected = dataset.injection("late_arriving_order")
    assert len(late) == expected.row_count
    assert set(late) == set(expected.affected_ids)


def test_ordinary_orders_are_recorded_promptly(dataset) -> None:
    """Non-injected rows must not drift past the late-arrival threshold, or the
    detection rule in the manifest would be meaningless."""
    orders = dataset.frame("orders")
    late_ids = set(dataset.injection("late_arriving_order").affected_ids)
    prompt = orders.loc[~orders["order_id"].isin(late_ids)]
    lag_days = (
        pd.to_datetime(prompt["record_created_at"]) - pd.to_datetime(prompt["order_date"])
    ).dt.days
    assert lag_days.max() <= 30


@pytest.mark.parametrize("issue_key", sorted(EXPECTED_ISSUE_KEYS))
def test_every_injection_documents_its_expected_handling(dataset, issue_key: str) -> None:
    injection = dataset.injection(issue_key)
    assert injection.detection.strip()
    assert injection.description.strip()
    assert injection.target_columns


def test_markdown_manifest_is_written_and_lists_every_issue(repo_root) -> None:
    doc = (repo_root / "docs" / "data_quality_injections.md").read_text(encoding="utf-8")
    for issue_key in EXPECTED_ISSUE_KEYS:
        assert issue_key in doc, f"{issue_key} missing from data_quality_injections.md"


def test_generating_elsewhere_leaves_the_committed_doc_alone(tmp_path, repo_root) -> None:
    """The repository doc describes the shipping dataset, not a test fixture.

    It used to be rewritten on every call to generate_dataset, so any fixture
    generating a 2%-scale dataset into a temp directory would silently replace
    the committed description of the full one — and did, in one commit. The
    refresh is now opt-in and only `ingest generate` asks for it.
    """
    doc_path = repo_root / "docs" / "data_quality_injections.md"
    before = doc_path.read_text(encoding="utf-8")

    generate_dataset(GeneratorConfig(seed=7, scale=0.01, output_dir=tmp_path))

    assert doc_path.read_text(encoding="utf-8") == before
    # The manifest still lands beside the CSVs it describes.
    assert (tmp_path / "_injection_manifest.json").exists()
