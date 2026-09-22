"""Phase 2 checks: the generator is deterministic, correctly shaped, and produces
data with the business characteristics PLAN.md specifies.
"""

from __future__ import annotations

import pandas as pd
import pytest

from ingestion.generate.config import BASE_ORDERS
from ingestion.generate.writer import file_digest

# Row-count targets are approximate by design: the demand model is stochastic, so
# asserting a band keeps recalibration from churning the suite. Determinism is
# pinned separately and exactly, by hash.
COUNT_TOLERANCE = 0.10

EXPECTED_TABLES = {
    "regions",
    "products",
    "product_price_history",
    "customers",
    "customer_changes",
    "orders",
    "order_lines",
    "returns",
}


def test_every_expected_csv_is_written(dataset) -> None:
    written = {path.stem for path in dataset.dir.glob("*.csv")}
    assert written == EXPECTED_TABLES


def test_manifest_files_are_written(dataset) -> None:
    assert (dataset.dir / "_injection_manifest.json").is_file()
    assert (dataset.dir / "_generation_summary.json").is_file()


@pytest.mark.parametrize(
    ("table", "expected_columns"),
    [
        ("regions", ["territory_id", "sales_territory", "country_code", "currency_code"]),
        ("products", ["product_id", "category", "subcategory", "brand"]),
        ("product_price_history", ["product_id", "valid_from", "valid_to", "list_price_usd"]),
        ("customers", ["customer_id", "email", "signup_date", "segment", "territory_id"]),
        ("customer_changes", ["customer_id", "changed_at", "field_name", "new_value"]),
        ("orders", ["order_id", "customer_id", "order_date", "currency_code"]),
        ("order_lines", ["order_line_id", "order_id", "product_id", "quantity"]),
        ("returns", ["return_id", "order_line_id", "return_date", "returned_quantity"]),
    ],
)
def test_expected_columns_present(dataset, table: str, expected_columns: list[str]) -> None:
    assert set(expected_columns) <= set(dataset.frame(table).columns)


def test_row_counts_near_targets(dataset) -> None:
    config = dataset.config
    checks = {
        "customers": config.n_customers,
        "products": config.n_products,
        "orders": config.target_orders,
        # PLAN.md pairs ~60k orders with ~180k lines: three per order.
        "order_lines": config.target_orders * 3,
    }
    for table, target in checks.items():
        actual = len(dataset.frame(table))
        assert abs(actual - target) / target <= COUNT_TOLERANCE, (
            f"{table}: {actual} is more than {COUNT_TOLERANCE:.0%} from target {target}"
        )


def test_scale_drives_row_counts(dataset) -> None:
    assert dataset.config.target_orders == round(BASE_ORDERS * dataset.config.scale)


# --- determinism ------------------------------------------------------------


def test_same_seed_produces_identical_csvs(dataset, generate_into) -> None:
    other = generate_into("repeat", seed=dataset.config.seed, scale=dataset.config.scale)
    for name in sorted(EXPECTED_TABLES):
        assert file_digest(dataset.dir / f"{name}.csv") == file_digest(other / f"{name}.csv"), (
            f"{name}.csv differs between runs with the same seed"
        )


def test_different_seed_produces_different_data(dataset, generate_into) -> None:
    other = generate_into("other-seed", seed=dataset.config.seed + 1, scale=dataset.config.scale)
    assert file_digest(dataset.dir / "orders.csv") != file_digest(other / "orders.csv")


def test_customer_count_does_not_perturb_the_catalogue(generate_into) -> None:
    """Changing the customer count must not change the product catalogue.

    This is the property the per-stream SeedSequence design buys: with a single
    shared generator, every file's contents would depend on every other file's
    row count, so any scale change would churn the entire dataset.
    """
    few = generate_into("few-customers", n_customers=500, n_products=60)
    many = generate_into("many-customers", n_customers=1500, n_products=60)

    assert file_digest(few / "products.csv") == file_digest(many / "products.csv")
    assert file_digest(few / "product_price_history.csv") == file_digest(
        many / "product_price_history.csv"
    )
    assert len(pd.read_csv(many / "customers.csv")) == 3 * len(pd.read_csv(few / "customers.csv"))


def test_late_batch_flag_does_not_perturb_other_tables(dataset, generate_into) -> None:
    """--late-batch only re-partitions orders; every other table is untouched."""
    split = generate_into(
        "late-independence", seed=dataset.config.seed, scale=dataset.config.scale, late_batch=True
    )
    for table in ("products", "customers", "customer_changes", "regions", "returns"):
        assert file_digest(dataset.dir / f"{table}.csv") == file_digest(split / f"{table}.csv"), (
            f"{table}.csv changed when --late-batch was passed"
        )


# --- referential integrity of the clean data --------------------------------


def test_order_customer_ids_all_resolve(dataset) -> None:
    orders = dataset.frame("orders")
    known = set(dataset.frame("customers")["customer_id"])
    assert set(orders["customer_id"]) <= known


def test_order_line_product_ids_resolve_except_injected_orphans(dataset) -> None:
    lines = dataset.frame("order_lines")
    known = set(dataset.frame("products")["product_id"])
    orphan_ids = set(dataset.injection("orphan_product_id").affected_ids)
    unresolved = lines.loc[~lines["product_id"].isin(known), "order_line_id"]
    assert set(unresolved) == orphan_ids


def test_order_line_order_ids_all_resolve(dataset) -> None:
    lines = dataset.frame("order_lines")
    assert set(lines["order_id"]) <= set(dataset.frame("orders")["order_id"])


def test_returns_reference_real_order_lines(dataset) -> None:
    returns = dataset.frame("returns")
    assert set(returns["order_line_id"]) <= set(dataset.frame("order_lines")["order_line_id"])


def test_customer_changes_reference_real_customers(dataset) -> None:
    changes = dataset.frame("customer_changes")
    assert set(changes["customer_id"]) <= set(dataset.frame("customers")["customer_id"])


def test_territories_resolve_to_regions(dataset) -> None:
    known = set(dataset.frame("regions")["territory_id"])
    assert set(dataset.frame("customers")["territory_id"]) <= known
    assert set(dataset.frame("orders")["territory_id"]) <= known


# --- dates and quantities ---------------------------------------------------


def test_order_dates_fall_inside_the_span(dataset) -> None:
    order_dates = pd.to_datetime(dataset.frame("orders")["order_date"])
    assert order_dates.min() >= pd.Timestamp(dataset.config.start_date)
    assert order_dates.max() <= pd.Timestamp(dataset.config.end_date)


def test_returns_happen_strictly_after_their_order(dataset) -> None:
    returns = dataset.frame("returns").merge(
        dataset.frame("orders")[["order_id", "order_date"]], on="order_id", how="left"
    )
    assert (pd.to_datetime(returns["return_date"]) > pd.to_datetime(returns["order_date"])).all()


def test_returned_quantity_never_exceeds_quantity_sold(dataset) -> None:
    lines = dataset.frame("order_lines").drop_duplicates("order_line_id")
    returns = dataset.frame("returns").merge(
        lines[["order_line_id", "quantity"]], on="order_line_id", how="left"
    )
    assert (returns["returned_quantity"] <= returns["quantity"].abs()).all()
    assert (returns["returned_quantity"] >= 1).all()


def test_price_history_ranges_do_not_overlap(dataset) -> None:
    history = dataset.frame("product_price_history").sort_values(["product_id", "valid_from"])
    previous_end = history.groupby("product_id")["valid_to"].shift(1)
    starts = history["valid_from"]
    overlapping = history.loc[previous_end.notna() & (starts < previous_end)]
    assert overlapping.empty


def test_cost_is_always_below_list_price(dataset) -> None:
    history = dataset.frame("product_price_history")
    assert (history["unit_cost_usd"] < history["list_price_usd"]).all()


def test_customer_emails_are_ascii_and_unique_when_present(dataset) -> None:
    emails = dataset.frame("customers")["email"].dropna()
    present = emails[emails.str.strip() != ""]
    assert present.map(str.isascii).all()
    assert present.str.strip().str.lower().is_unique


# --- business characteristics ----------------------------------------------


def test_q4_is_the_seasonal_peak(full_dataset) -> None:
    """Averaged per month-occurrence: the span ends in August, so Sep-Dec occur
    fewer times than Jan-Aug and raw totals would understate Q4."""
    order_months = pd.to_datetime(full_dataset.frame("orders")["order_date"]).dt.to_period("M")
    per_month = order_months.value_counts()
    by_calendar_month = per_month.groupby([p.month for p in per_month.index]).mean()
    q4 = by_calendar_month.loc[[10, 11, 12]].mean()
    rest = by_calendar_month.loc[[1, 2, 3, 4, 5, 6, 7, 8, 9]].mean()
    assert q4 > rest * 1.15, f"Q4 average {q4:.0f} is not a clear peak over {rest:.0f}"
    assert by_calendar_month.idxmax() in (11, 12)


def test_year_over_year_growth_is_in_the_planned_band(full_dataset) -> None:
    """PLAN.md specifies ~12-18% YoY. 2026 is a partial year, so it is excluded."""
    years = pd.to_datetime(full_dataset.frame("orders")["order_date"]).dt.year
    counts = years.value_counts().sort_index()
    for year in (2024, 2025):
        growth = counts[year] / counts[year - 1] - 1
        assert 0.12 <= growth <= 0.18, f"{year} YoY growth {growth:.1%} outside 12-18%"


def test_cohort_retention_decays(full_dataset) -> None:
    orders = full_dataset.frame("orders").merge(
        full_dataset.frame("customers")[["customer_id", "signup_date"]],
        on="customer_id",
        how="left",
    )
    signup_month = pd.to_datetime(orders["signup_date"]).dt.to_period("M")
    order_month = pd.to_datetime(orders["order_date"]).dt.to_period("M")
    in_window = signup_month >= pd.Period(full_dataset.config.start_date, freq="M")
    cohorts = orders.loc[in_window].assign(
        cohort=signup_month[in_window],
        months_since=(order_month[in_window] - signup_month[in_window]).apply(lambda x: x.n),
    )
    size = cohorts.groupby("cohort")["customer_id"].nunique()
    active = cohorts.groupby(["cohort", "months_since"])["customer_id"].nunique()
    retention = (active / size).groupby("months_since").mean()
    assert retention[1] > retention[6] > retention[12]


def test_return_rate_by_category_is_between_6_and_12_percent(full_dataset) -> None:
    """The KPI is returned units over units sold, so the check is unit-weighted."""
    lines = full_dataset.frame("order_lines").drop_duplicates("order_line_id")
    lines = lines.loc[lines["quantity"] > 0]
    # Category text is deliberately fragmented by the casing injection, so
    # normalise it the way stg_products will before grouping.
    products = full_dataset.frame("products")[["product_id", "category"]].assign(
        category=lambda df: df["category"].str.strip().str.title()
    )
    lines = lines.merge(products, on="product_id", how="inner")
    returns = full_dataset.frame("returns").merge(
        lines[["order_line_id", "category"]], on="order_line_id", how="inner"
    )
    sold = lines.groupby("category")["quantity"].sum()
    returned = returns.groupby("category")["returned_quantity"].sum()
    rate = (returned / sold).dropna()
    assert not rate.empty
    assert rate.between(0.06, 0.12).all(), f"out of band: {rate.round(4).to_dict()}"


def test_all_five_currencies_are_represented(dataset) -> None:
    currencies = set(dataset.frame("orders")["currency_code"])
    assert currencies == {"USD", "CAD", "MXN", "GBP", "EUR"}


def test_customer_segment_changes_are_about_five_percent(dataset) -> None:
    changed = dataset.frame("customer_changes")["customer_id"].nunique()
    share = changed / len(dataset.frame("customers"))
    assert 0.03 <= share <= 0.07, f"{share:.2%} of customers changed, expected ~5%"


def test_line_amounts_are_internally_consistent(dataset) -> None:
    lines = dataset.frame("order_lines")
    clean = lines.loc[lines["quantity"] > 0]
    expected_gross = (clean["unit_price_local"] * clean["quantity"]).round(2)
    assert (expected_gross - clean["gross_amount_local"]).abs().max() < 0.011
    expected_net = (clean["gross_amount_local"] - clean["discount_amount_local"]).round(2)
    assert (expected_net - clean["net_amount_local"]).abs().max() < 0.011


# --- late-arriving delta batch ---------------------------------------------


def test_late_batch_splits_orders_without_losing_any(dataset, generate_into) -> None:
    late_dir = generate_into(
        "late", seed=dataset.config.seed, scale=dataset.config.scale, late_batch=True
    )
    main = pd.read_csv(late_dir / "orders.csv")
    late = pd.read_csv(late_dir / "orders_late.csv")
    assert len(late) > 0
    assert len(main) + len(late) == len(dataset.frame("orders"))
    assert set(main["order_id"]).isdisjoint(set(late["order_id"]))

    main_lines = pd.read_csv(late_dir / "order_lines.csv")
    late_lines = pd.read_csv(late_dir / "order_lines_late.csv")
    assert len(main_lines) + len(late_lines) == len(dataset.frame("order_lines"))
    # Every withheld line belongs to a withheld order, so the delta is loadable alone.
    assert set(late_lines["order_id"]) <= set(late["order_id"])
