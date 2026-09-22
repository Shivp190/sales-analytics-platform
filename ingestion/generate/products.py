"""Product catalogue and its price/cost timeline.

``products.csv`` holds the attributes that never change; every price and cost a
product has ever carried lives in ``product_price_history.csv`` with a
``[valid_from, valid_to)`` range. Phase 6 needs that history to value COGS at the
cost in force on the order date.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from ingestion.generate.config import GeneratorConfig
from ingestion.generate.reference import (
    BRANDS,
    CATEGORY_MARGIN_BANDS,
    CATEGORY_PRICE_BANDS,
    CATEGORY_TREE,
    CATEGORY_WEIGHTS,
    PRICE_CHANGE_REASONS,
)

# A product's price is revised this many times across the span.
MIN_PRICE_PERIODS = 2
MAX_PRICE_PERIODS = 4

# Open-ended ranges use a far-future sentinel so SQL range logic stays simple.
FAR_FUTURE = date(9999, 12, 31)

PRODUCT_COLUMNS = [
    "product_id",
    "product_name",
    "category",
    "subcategory",
    "brand",
    "launch_date",
    "is_active",
]

PRICE_HISTORY_COLUMNS = [
    "product_id",
    "valid_from",
    "valid_to",
    "list_price_usd",
    "unit_cost_usd",
    "change_reason",
]


def _price_point(rng: np.random.Generator, low: float, high: float) -> float:
    """A plausible shelf price: log-uniform in the band, rounded to .99/.95/.00."""
    value = float(np.exp(rng.uniform(np.log(low), np.log(high))))
    if value < 50:
        return round(np.floor(value) + 0.99, 2)
    if value < 500:
        return round(np.floor(value / 5) * 5 + 4.95, 2)
    return round(np.floor(value / 10) * 10, 2)


def generate_products(config: GeneratorConfig) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return ``(products, price_history)``."""
    rng = config.rng("products")
    price_rng = config.rng("prices")
    fake = config.faker("products")

    n = config.n_products
    categories = list(CATEGORY_TREE)
    cat_probs = np.array([CATEGORY_WEIGHTS[c] for c in categories])
    chosen_categories = rng.choice(categories, size=n, p=cat_probs)

    records: list[dict[str, object]] = []
    history: list[dict[str, object]] = []

    span_days = (config.end_date - config.start_date).days

    for i, category in enumerate(chosen_categories, start=1):
        product_id = f"P{i:05d}"
        subcategory = str(rng.choice(CATEGORY_TREE[category]))
        brand = str(rng.choice(BRANDS))

        # Most of the catalogue predates the window; the rest launches into it.
        if rng.random() < 0.72:
            launch = config.start_date - timedelta(days=int(rng.integers(30, 900)))
        else:
            launch = config.start_date + timedelta(days=int(rng.integers(0, span_days - 60)))

        noun = subcategory[:-1] if subcategory.endswith("s") else subcategory
        name = f"{brand} {fake.word().capitalize()} {noun}"
        records.append(
            {
                "product_id": product_id,
                "product_name": name,
                "category": category,
                "subcategory": subcategory,
                "brand": brand,
                "launch_date": launch.isoformat(),
                "is_active": "true" if rng.random() < 0.93 else "false",
            }
        )

        # --- price timeline ---
        low, high = CATEGORY_PRICE_BANDS[category]
        margin_low, margin_high = CATEGORY_MARGIN_BANDS[category]
        list_price = _price_point(price_rng, low, high)
        margin = float(price_rng.uniform(margin_low, margin_high))

        n_periods = int(price_rng.integers(MIN_PRICE_PERIODS, MAX_PRICE_PERIODS + 1))
        first_from = min(launch, config.start_date)
        # Change dates strictly inside the span, sorted, so ranges never overlap.
        change_days = sorted(
            int(d)
            for d in price_rng.choice(
                np.arange(60, max(span_days - 30, 90)), size=n_periods - 1, replace=False
            )
        )
        boundaries = [first_from] + [config.start_date + timedelta(days=d) for d in change_days]

        for period, valid_from in enumerate(boundaries):
            valid_to = boundaries[period + 1] if period + 1 < len(boundaries) else FAR_FUTURE
            if period > 0:
                # Prices drift up, costs drift up slightly faster: margin erodes.
                list_price = round(list_price * float(price_rng.uniform(1.01, 1.09)), 2)
                margin = float(np.clip(margin - price_rng.uniform(0.0, 0.03), 0.05, 0.85))
            history.append(
                {
                    "product_id": product_id,
                    "valid_from": valid_from.isoformat(),
                    "valid_to": valid_to.isoformat(),
                    "list_price_usd": round(list_price, 2),
                    "unit_cost_usd": round(list_price * (1.0 - margin), 2),
                    "change_reason": (
                        "initial_price"
                        if period == 0
                        else str(price_rng.choice(PRICE_CHANGE_REASONS))
                    ),
                }
            )

    products = pd.DataFrame.from_records(records, columns=PRODUCT_COLUMNS)
    price_history = pd.DataFrame.from_records(history, columns=PRICE_HISTORY_COLUMNS)
    return products, price_history
