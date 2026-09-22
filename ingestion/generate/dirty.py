"""Deliberate data-quality defects, injected last and recorded exactly.

Every mutation here is written to a manifest so the downstream phases can assert
against it rather than eyeball it: Phase 4's rejected-row counts must reconcile
to ``_injection_manifest.json`` exactly, and the clean ground truth stays
reconstructible by excluding the recorded row ids.

Target volumes are picked so the total lands inside PLAN.md's 1-2% of all rows.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from ingestion.generate.config import GeneratorConfig

# Share of each table's rows that receive a given defect.
DUPLICATE_LINE_SHARE = 0.005
NEGATIVE_QUANTITY_SHARE = 0.004
ORPHAN_PRODUCT_SHARE = 0.003
NULL_EMAIL_SHARE = 0.015
CUSTOMER_CASING_SHARE = 0.020
PRODUCT_CASING_SHARE = 0.050
LATE_ARRIVAL_SHARE = 0.012

# Records stamped more than this long after the order date count as late.
LATE_ARRIVAL_THRESHOLD_DAYS = 30
LATE_ARRIVAL_MIN_DAYS = 31
LATE_ARRIVAL_MAX_DAYS = 90

ORPHAN_PRODUCT_IDS = ("P90001", "P90002", "P90003", "P99999")


@dataclass
class Injection:
    """One documented defect applied to one table."""

    issue_key: str
    title: str
    description: str
    target_file: str
    target_columns: list[str]
    row_count: int
    share_of_table: float
    detection: str
    affected_ids: list[str] = field(default_factory=list)


@dataclass
class InjectionManifest:
    """Everything injected in one generation run."""

    seed: int
    scale: float
    generated_at: str
    injections: list[Injection] = field(default_factory=list)
    table_row_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_rows_affected(self) -> int:
        return sum(i.row_count for i in self.injections)

    @property
    def total_rows(self) -> int:
        return sum(self.table_row_counts.values())

    @property
    def share_of_all_rows(self) -> float:
        return self.total_rows_affected / self.total_rows if self.total_rows else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "seed": self.seed,
            "scale": self.scale,
            "generated_at": self.generated_at,
            "table_row_counts": self.table_row_counts,
            "total_rows": self.total_rows,
            "total_rows_affected": self.total_rows_affected,
            "share_of_all_rows": round(self.share_of_all_rows, 6),
            "injections": [asdict(i) for i in self.injections],
        }

    def by_key(self, issue_key: str) -> Injection:
        for injection in self.injections:
            if injection.issue_key == issue_key:
                return injection
        raise KeyError(issue_key)


def _sample(rng: np.random.Generator, n_rows: int, share: float) -> np.ndarray:
    """A sorted sample of positions, at least one row when the table is tiny."""
    count = min(n_rows, max(1, round(n_rows * share)))
    return np.sort(rng.choice(n_rows, size=count, replace=False))


def _messy_text(rng: np.random.Generator, value: str) -> str:
    """Casing and whitespace damage of the kind hand-keyed data really carries."""
    style = rng.integers(0, 4)
    dirty = value.upper() if style in (0, 2) else value.title()
    lead = " " * int(rng.integers(0, 3))
    trail = " " * int(rng.integers(1, 4))
    return f"{lead}{dirty}{trail}" if style >= 2 else f"{dirty}{trail}"


def inject_defects(
    config: GeneratorConfig, frames: dict[str, pd.DataFrame]
) -> tuple[dict[str, pd.DataFrame], InjectionManifest]:
    """Apply every defect and return ``(mutated frames, manifest)``."""
    frames = {name: df.copy() for name, df in frames.items()}
    manifest = InjectionManifest(
        seed=config.seed,
        scale=config.scale,
        generated_at=datetime.now().astimezone().replace(microsecond=0).isoformat(),
    )

    _inject_order_line_defects(config.rng("dirty_lines"), frames, manifest)
    _inject_customer_defects(config.rng("dirty_customers"), frames, manifest)
    _inject_product_casing(config.rng("dirty_products"), frames, manifest)
    _inject_late_arrivals(config.rng("dirty_orders"), frames, manifest)

    manifest.table_row_counts = {name: len(df) for name, df in frames.items()}
    return frames, manifest


def _inject_order_line_defects(
    rng: np.random.Generator,
    frames: dict[str, pd.DataFrame],
    manifest: InjectionManifest,
) -> None:
    """Duplicates, negative quantities, and orphan product ids — disjoint sets.

    Sampling one pool and slicing it keeps the three defects from landing on the
    same row, so the manifest's counts stay exact and independently checkable.
    """
    lines = frames["order_lines"]
    n = len(lines)
    total_share = DUPLICATE_LINE_SHARE + NEGATIVE_QUANTITY_SHARE + ORPHAN_PRODUCT_SHARE
    pool = _sample(rng, n, total_share)
    rng.shuffle(pool)

    n_dup = max(1, round(n * DUPLICATE_LINE_SHARE))
    n_neg = max(1, round(n * NEGATIVE_QUANTITY_SHARE))
    dup_pos, neg_pos, orphan_pos = (
        np.sort(pool[:n_dup]),
        np.sort(pool[n_dup : n_dup + n_neg]),
        np.sort(pool[n_dup + n_neg :]),
    )

    # --- negative quantities (amounts left alone, so the row is self-inconsistent)
    neg_ids = lines.iloc[neg_pos]["order_line_id"].tolist()
    lines.iloc[neg_pos, lines.columns.get_loc("quantity")] = -lines.iloc[neg_pos][
        "quantity"
    ].to_numpy()
    manifest.injections.append(
        Injection(
            issue_key="negative_quantity",
            title="Negative order line quantities",
            description=(
                "Quantity sign flipped while the monetary amounts are left intact, so "
                "the row contradicts itself the way a bad correction entry does."
            ),
            target_file="order_lines.csv",
            target_columns=["quantity"],
            row_count=len(neg_ids),
            share_of_table=round(len(neg_ids) / n, 6),
            detection="Routed to stg_order_lines_rejected by the quantity > 0 rule.",
            affected_ids=neg_ids,
        )
    )

    # --- orphan product ids
    orphan_ids = lines.iloc[orphan_pos]["order_line_id"].tolist()
    replacements = rng.choice(ORPHAN_PRODUCT_IDS, size=len(orphan_pos))
    lines.iloc[orphan_pos, lines.columns.get_loc("product_id")] = replacements
    manifest.injections.append(
        Injection(
            issue_key="orphan_product_id",
            title="Order lines referencing products that do not exist",
            description=(
                "product_id replaced with an id absent from products.csv, imitating a "
                "delisted SKU that the order system still references."
            ),
            target_file="order_lines.csv",
            target_columns=["product_id"],
            row_count=len(orphan_ids),
            share_of_table=round(len(orphan_ids) / n, 6),
            detection="Routed to stg_order_lines_rejected by the product foreign key rule.",
            affected_ids=orphan_ids,
        )
    )

    # --- exact duplicate rows, appended so the originals keep their position
    dup_ids = lines.iloc[dup_pos]["order_line_id"].tolist()
    frames["order_lines"] = pd.concat([lines, lines.iloc[dup_pos]], ignore_index=True)
    manifest.injections.append(
        Injection(
            issue_key="duplicate_order_line",
            title="Duplicated order lines",
            description=(
                "Whole rows repeated, order_line_id included, as a replayed message or "
                "double-submitted batch would produce."
            ),
            target_file="order_lines.csv",
            target_columns=["order_line_id"],
            row_count=len(dup_ids),
            share_of_table=round(len(dup_ids) / n, 6),
            detection="Collapsed by the dedupe in stg_order_lines; count must reconcile.",
            affected_ids=dup_ids,
        )
    )


def _inject_customer_defects(
    rng: np.random.Generator,
    frames: dict[str, pd.DataFrame],
    manifest: InjectionManifest,
) -> None:
    """Null emails and messy name/email text, on disjoint customer sets."""
    customers = frames["customers"]
    n = len(customers)
    pool = _sample(rng, n, NULL_EMAIL_SHARE + CUSTOMER_CASING_SHARE)
    rng.shuffle(pool)
    n_null = max(1, round(n * NULL_EMAIL_SHARE))
    null_pos, casing_pos = np.sort(pool[:n_null]), np.sort(pool[n_null:])

    null_ids = customers.iloc[null_pos]["customer_id"].tolist()
    customers.iloc[null_pos, customers.columns.get_loc("email")] = ""
    manifest.injections.append(
        Injection(
            issue_key="null_email",
            title="Customers with no email address",
            description="Email blanked, as happens for records imported from offline channels.",
            target_file="customers.csv",
            target_columns=["email"],
            row_count=len(null_ids),
            share_of_table=round(len(null_ids) / n, 6),
            detection="not_null test on stg_customers.email, warn severity (not an error).",
            affected_ids=null_ids,
        )
    )

    casing_ids = customers.iloc[casing_pos]["customer_id"].tolist()
    for column in ("email", "first_name", "last_name"):
        col_idx = customers.columns.get_loc(column)
        values = customers.iloc[casing_pos][column].tolist()
        customers.iloc[casing_pos, col_idx] = [_messy_text(rng, str(v)) for v in values]
    manifest.injections.append(
        Injection(
            issue_key="customer_text_casing",
            title="Inconsistent casing and stray whitespace on customer text",
            description=(
                "Names and emails upper/title-cased and padded with leading or trailing spaces."
            ),
            target_file="customers.csv",
            target_columns=["email", "first_name", "last_name"],
            row_count=len(casing_ids),
            share_of_table=round(len(casing_ids) / n, 6),
            detection="Normalised by trim/lower in stg_customers; no rows are lost.",
            affected_ids=casing_ids,
        )
    )


def _inject_product_casing(
    rng: np.random.Generator,
    frames: dict[str, pd.DataFrame],
    manifest: InjectionManifest,
) -> None:
    """Messy category and brand text, which would otherwise fragment groupings."""
    products = frames["products"]
    n = len(products)
    positions = _sample(rng, n, PRODUCT_CASING_SHARE)
    affected = products.iloc[positions]["product_id"].tolist()
    for column in ("category", "brand"):
        col_idx = products.columns.get_loc(column)
        values = products.iloc[positions][column].tolist()
        products.iloc[positions, col_idx] = [_messy_text(rng, str(v)) for v in values]
    manifest.injections.append(
        Injection(
            issue_key="product_text_casing",
            title="Inconsistent casing and stray whitespace on product text",
            description=(
                "Category and brand re-cased and padded, which would otherwise split one "
                "category into several in every group-by."
            ),
            target_file="products.csv",
            target_columns=["category", "brand"],
            row_count=len(affected),
            share_of_table=round(len(affected) / n, 6),
            detection="Normalised by trim/initcap in stg_products; no rows are lost.",
            affected_ids=affected,
        )
    )


def _inject_late_arrivals(
    rng: np.random.Generator,
    frames: dict[str, pd.DataFrame],
    manifest: InjectionManifest,
) -> None:
    """Orders whose record landed weeks after the sale happened."""
    orders = frames["orders"]
    n = len(orders)
    positions = _sample(rng, n, LATE_ARRIVAL_SHARE)
    affected = orders.iloc[positions]["order_id"].tolist()

    delays = rng.integers(LATE_ARRIVAL_MIN_DAYS, LATE_ARRIVAL_MAX_DAYS + 1, size=len(positions))
    created = pd.to_datetime(orders.iloc[positions]["record_created_at"]) + pd.to_timedelta(
        delays, unit="D"
    )
    orders.iloc[positions, orders.columns.get_loc("record_created_at")] = created.dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    ).to_numpy()

    manifest.injections.append(
        Injection(
            issue_key="late_arriving_order",
            title="Late-arriving order records",
            description=(
                f"record_created_at pushed {LATE_ARRIVAL_MIN_DAYS}-{LATE_ARRIVAL_MAX_DAYS} days "
                "past the order date, as a delayed partner feed would deliver."
            ),
            target_file="orders.csv",
            target_columns=["record_created_at"],
            row_count=len(affected),
            share_of_table=round(len(affected) / n, 6),
            detection=(
                f"record_created_at - order_date > {LATE_ARRIVAL_THRESHOLD_DAYS} days; the "
                "incremental fact load must still pick these up."
            ),
            affected_ids=affected,
        )
    )
