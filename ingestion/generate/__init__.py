"""Deterministic synthetic data generation (Phase 2).

``generate_dataset`` runs the whole pipeline — reference data, catalogue,
customers, demand model, returns, defect injection — and writes CSVs plus both
injection manifests.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ingestion.config import REPO_ROOT
from ingestion.generate.config import LATE_BATCH_SHARE, GeneratorConfig
from ingestion.generate.customers import generate_customers
from ingestion.generate.dirty import InjectionManifest, inject_defects
from ingestion.generate.orders import generate_orders
from ingestion.generate.products import generate_products
from ingestion.generate.reference import TERRITORIES
from ingestion.generate.returns import generate_returns
from ingestion.generate.writer import (
    write_frames,
    write_injection_json,
    write_injection_markdown,
    write_summary_json,
)

logger = logging.getLogger(__name__)

REGION_COLUMNS = [
    "territory_id",
    "sales_territory",
    "country_code",
    "country_name",
    "region",
    "currency_code",
]

# Order matters: it is the order tables are written and logged in.
TABLE_NAMES = (
    "regions",
    "products",
    "product_price_history",
    "customers",
    "customer_changes",
    "orders",
    "order_lines",
    "returns",
)


@dataclass
class GenerationResult:
    """What a generation run produced."""

    config: GeneratorConfig
    frames: dict[str, pd.DataFrame]
    manifest: InjectionManifest
    paths: dict[str, Path]
    elapsed_seconds: float

    @property
    def row_counts(self) -> dict[str, int]:
        return {name: len(frame) for name, frame in self.frames.items()}


def generate_regions() -> pd.DataFrame:
    """The country -> region -> sales territory hierarchy."""
    return pd.DataFrame.from_records(list(TERRITORIES), columns=REGION_COLUMNS)


def build_frames(config: GeneratorConfig) -> tuple[dict[str, pd.DataFrame], InjectionManifest]:
    """Generate every table and inject the documented defects."""
    regions = generate_regions()
    products, price_history = generate_products(config)
    customers, changes, territory_timeline = generate_customers(config)
    orders, order_lines = generate_orders(
        config, customers, territory_timeline, price_history, products
    )
    returns = generate_returns(config, orders, order_lines, products)

    clean = {
        "regions": regions,
        "products": products,
        "product_price_history": price_history,
        "customers": customers,
        "customer_changes": changes,
        "orders": orders,
        "order_lines": order_lines,
        "returns": returns,
    }
    frames, manifest = inject_defects(config, clean)
    return {name: frames[name] for name in TABLE_NAMES}, manifest


def split_late_batch(
    config: GeneratorConfig, frames: dict[str, pd.DataFrame]
) -> dict[str, pd.DataFrame]:
    """Withhold a slice of orders into a separate delta batch.

    Phase 6 needs a second batch to prove that an incremental fact run lands on
    the same totals as a full refresh. Without ``--late-batch`` every order stays
    in the main files, so the two modes describe the same dataset.
    """
    rng = config.rng("late")
    orders = frames["orders"]
    n_late = max(1, round(len(orders) * LATE_BATCH_SHARE))
    late_pos = np.sort(rng.choice(len(orders), size=n_late, replace=False))
    late_order_ids = set(orders.iloc[late_pos]["order_id"])

    is_late_order = orders["order_id"].isin(late_order_ids)
    is_late_line = frames["order_lines"]["order_id"].isin(late_order_ids)

    frames["orders_late"] = orders.loc[is_late_order].reset_index(drop=True)
    frames["order_lines_late"] = frames["order_lines"].loc[is_late_line].reset_index(drop=True)
    frames["orders"] = orders.loc[~is_late_order].reset_index(drop=True)
    frames["order_lines"] = frames["order_lines"].loc[~is_late_line].reset_index(drop=True)
    return frames


def generate_dataset(config: GeneratorConfig, repo_root: Path = REPO_ROOT) -> GenerationResult:
    """Generate, inject, and write the full dataset."""
    started = time.perf_counter()
    logger.info(
        "generating dataset seed=%s scale=%s span=%s..%s",
        config.seed,
        config.scale,
        config.start_date,
        config.end_date,
    )

    frames, manifest = build_frames(config)
    if config.late_batch:
        frames = split_late_batch(config, frames)
        manifest.table_row_counts = {name: len(df) for name, df in frames.items()}

    paths = write_frames(frames, config.output_dir)
    write_injection_json(manifest, config.output_dir)
    write_summary_json(manifest, paths, config.output_dir)
    # The manifest JSON always lands beside its own CSVs; the repository doc is
    # only refreshed on an explicit run, so a test fixture generating a 2%-scale
    # dataset into a temp directory cannot rewrite the committed description of
    # the shipping one.
    if config.write_repo_docs:
        write_injection_markdown(manifest, repo_root)

    elapsed = time.perf_counter() - started
    for name, frame in frames.items():
        logger.info("wrote %-22s %8d rows", f"{name}.csv", len(frame))
    logger.info(
        "generated %d rows across %d files in %.2fs",
        sum(len(f) for f in frames.values()),
        len(frames),
        elapsed,
    )
    return GenerationResult(
        config=config, frames=frames, manifest=manifest, paths=paths, elapsed_seconds=elapsed
    )


__all__ = [
    "GenerationResult",
    "GeneratorConfig",
    "build_frames",
    "generate_dataset",
    "generate_regions",
]
