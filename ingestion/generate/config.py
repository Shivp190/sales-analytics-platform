"""Configuration and random-stream management for the synthetic data generator.

Every random draw in the generator comes from a named stream derived from a
single seed via :class:`numpy.random.SeedSequence`. Streams are independent, so
changing the customer count does not perturb the products file — see
``STREAM_NAMES``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
from faker import Faker

from ingestion.config import REPO_ROOT

# Span and scale targets come from PLAN.md's locked design decisions.
DEFAULT_START_DATE = date(2023, 1, 1)
DEFAULT_END_DATE = date(2026, 8, 31)

# Customers are acquired starting this many months before the order window, so
# the business already has a mature base on day one rather than ramping from
# zero (which would show up as triple-digit YoY growth in the first years).
PRE_WINDOW_ACQUISITION_MONTHS = 36

BASE_CUSTOMERS = 8_000
BASE_PRODUCTS = 400
BASE_ORDERS = 60_000

# Calibrated so the demand model lands near BASE_ORDERS at scale 1.0 while
# keeping measured YoY growth inside PLAN.md's 12-18% band.
ORDER_INTENSITY = 1.70

# Share of orders withheld into the late-arriving delta batch (--late-batch).
LATE_BATCH_SHARE = 0.015

# Append-only: a stream's position fixes its values, so new streams go at the
# end to avoid churning every previously generated file.
STREAM_NAMES = (
    "regions",
    "products",
    "prices",
    "customers",
    "changes",
    "orders",
    "lines",
    "returns",
    "late",
    # One stream per injection target. A single shared "dirty" stream would make
    # the products a run damages depend on how many order lines it generated,
    # coupling tables that are meant to be independent.
    "dirty_lines",
    "dirty_customers",
    "dirty_products",
    "dirty_orders",
)


@dataclass(frozen=True)
class GeneratorConfig:
    """Everything the generator needs to produce a reproducible dataset."""

    seed: int = 42
    scale: float = 1.0
    start_date: date = DEFAULT_START_DATE
    end_date: date = DEFAULT_END_DATE
    output_dir: Path = REPO_ROOT / "data" / "raw"
    late_batch: bool = False
    # Whether to refresh docs/data_quality_injections.md in the repository.
    # Off by default: the doc describes the shipping dataset, and every test
    # fixture that generates into a temp directory would otherwise overwrite it
    # with whatever scale that fixture happened to use. The CLI turns it on.
    write_repo_docs: bool = False
    # Pin a table's size independently of ``scale``. Useful for a small catalogue
    # against a large fact table, and for proving that one table's size does not
    # perturb another's contents.
    n_customers_override: int | None = None
    n_products_override: int | None = None

    def __post_init__(self) -> None:
        if self.scale <= 0:
            raise ValueError(f"scale must be positive, got {self.scale}")
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")

    # -- scaled row targets -------------------------------------------------

    @property
    def n_customers(self) -> int:
        if self.n_customers_override is not None:
            return self.n_customers_override
        return max(20, round(BASE_CUSTOMERS * self.scale))

    @property
    def n_products(self) -> int:
        if self.n_products_override is not None:
            return self.n_products_override
        return max(20, round(BASE_PRODUCTS * self.scale))

    @property
    def target_orders(self) -> int:
        return max(50, round(BASE_ORDERS * self.scale))

    # -- calendar -----------------------------------------------------------

    @property
    def acquisition_start_date(self) -> date:
        """When customer acquisition begins — before the order window opens."""
        total = (self.start_date.year * 12 + self.start_date.month - 1) - (
            PRE_WINDOW_ACQUISITION_MONTHS
        )
        return date(total // 12, total % 12 + 1, 1)

    def _months_between(self, first: date, last: date) -> list[date]:
        months: list[date] = []
        year, month = first.year, first.month
        while date(year, month, 1) <= last:
            months.append(date(year, month, 1))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return months

    @property
    def month_starts(self) -> list[date]:
        """First day of every month in the order window, inclusive."""
        return self._months_between(self.start_date, self.end_date)

    @property
    def acquisition_month_starts(self) -> list[date]:
        """First day of every month in which customers can be acquired."""
        return self._months_between(self.acquisition_start_date, self.end_date)

    @property
    def n_months(self) -> int:
        return len(self.month_starts)

    # -- random streams -----------------------------------------------------

    def rng(self, stream: str) -> np.random.Generator:
        """An independent generator for a named stream."""
        if stream not in STREAM_NAMES:
            raise KeyError(f"unknown stream {stream!r}; add it to STREAM_NAMES")
        seed_seq = np.random.SeedSequence(self.seed, spawn_key=(STREAM_NAMES.index(stream),))
        return np.random.default_rng(seed_seq)

    def faker(self, stream: str, locale: str = "en_US") -> Faker:
        """A Faker instance seeded from a named stream, pinned to one locale."""
        fake = Faker(locale)
        fake.seed_instance(int(self.rng(stream).integers(0, 2**31 - 1)))
        return fake
