"""Returns, at one row per returned order line.

Return propensity varies by product category (PLAN.md asks for 6-12%), the lag
between purchase and return follows a shifted gamma, and the reason mix differs
by category — furniture arrives damaged, apparel does not fit.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ingestion.generate.config import GeneratorConfig
from ingestion.generate.reference import (
    CATEGORY_RETURN_RATE,
    ITEM_CONDITION_WEIGHTS,
    ITEM_CONDITIONS,
    RETURN_LAG_MAX_DAYS,
    RETURN_LAG_MIN_DAYS,
    RETURN_LAG_SCALE,
    RETURN_LAG_SHAPE,
    RETURN_REASON_WEIGHTS,
    RETURN_REASONS,
)

# Most returns send the whole line back; the rest are partial.
FULL_RETURN_SHARE = 0.80

RETURN_COLUMNS = [
    "return_id",
    "order_line_id",
    "order_id",
    "return_date",
    "returned_quantity",
    "refund_amount_local",
    "reason_code",
    "item_condition",
]


def generate_returns(
    config: GeneratorConfig,
    orders: pd.DataFrame,
    order_lines: pd.DataFrame,
    products: pd.DataFrame,
) -> pd.DataFrame:
    """Return the returns frame, one row per returned order line."""
    rng = config.rng("returns")

    lines = order_lines.merge(
        products[["product_id", "category"]], on="product_id", how="left"
    ).merge(orders[["order_id", "order_date"]], on="order_id", how="left")

    rates = lines["category"].map(CATEGORY_RETURN_RATE).to_numpy()
    returned = rng.random(len(lines)) < rates
    returns = lines.loc[returned].reset_index(drop=True)
    if returns.empty:
        return pd.DataFrame(columns=RETURN_COLUMNS)

    n = len(returns)

    # --- when ---------------------------------------------------------------
    lag_days = np.round(rng.gamma(RETURN_LAG_SHAPE, RETURN_LAG_SCALE, size=n)).astype(int)
    lag_days = np.clip(lag_days, RETURN_LAG_MIN_DAYS, RETURN_LAG_MAX_DAYS)
    order_dates = pd.to_datetime(returns["order_date"])
    return_dates = order_dates + pd.to_timedelta(lag_days, unit="D")

    # A return that would land past the end of the span simply has not happened
    # yet as far as this dataset is concerned. Dropping beats clamping, which
    # would produce returns dated on their own order date.
    within_span = return_dates <= pd.Timestamp(config.end_date)
    returns = returns.loc[within_span.to_numpy()].reset_index(drop=True)
    return_dates = return_dates.loc[within_span.to_numpy()].reset_index(drop=True)
    n = len(returns)

    # --- how much -----------------------------------------------------------
    quantity = returns["quantity"].to_numpy()
    full = rng.random(n) < FULL_RETURN_SHARE
    partial = 1 + (rng.random(n) * np.maximum(quantity - 1, 0)).astype(int)
    returned_quantity = np.where(full, quantity, partial)
    returned_quantity = np.clip(returned_quantity, 1, quantity)

    refund = np.round(returns["net_amount_local"].to_numpy() * (returned_quantity / quantity), 2)

    # --- why ----------------------------------------------------------------
    reason_code = np.empty(n, dtype=object)
    for category, weights in RETURN_REASON_WEIGHTS.items():
        mask = (returns["category"] == category).to_numpy()
        if mask.any():
            reason_code[mask] = rng.choice(
                RETURN_REASONS, size=int(mask.sum()), p=np.array(weights)
            )

    return pd.DataFrame(
        {
            "return_id": [f"RET{i:07d}" for i in range(1, n + 1)],
            "order_line_id": returns["order_line_id"],
            "order_id": returns["order_id"],
            "return_date": return_dates.dt.strftime("%Y-%m-%d"),
            "returned_quantity": returned_quantity,
            "refund_amount_local": refund,
            "reason_code": reason_code,
            "item_condition": rng.choice(
                ITEM_CONDITIONS, size=n, p=np.array(ITEM_CONDITION_WEIGHTS)
            ),
        },
        columns=RETURN_COLUMNS,
    )[RETURN_COLUMNS]
