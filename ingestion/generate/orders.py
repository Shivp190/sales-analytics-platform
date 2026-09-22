"""Orders and order lines.

Orders are not sampled independently. They fall out of a per-customer monthly
activity process, so seasonality, YoY growth, and cohort retention emerge as
consequences of one model rather than three separately faked signals:

    p(active in month k after acquisition)
        = intensity
        * p0[segment] * (plateau + (1 - plateau) * exp(-k / tau))  # decay
        * seasonality[calendar month]                              # Q4 peak

    ... for as long as the customer is alive; each one draws a lifetime from an
    exponential with a segment-specific mean, after which they never order again.

YoY growth is deliberately absent here. It enters through the acquisition rate
in ``customers.py``: the business grows by winning more customers, and once the
base is mature, order growth tracks acquisition growth. Applying a growth factor
here as well would compound the two.

The activity draw is a customers x months boolean matrix, so the whole thing is
vectorised.
"""

from __future__ import annotations

import calendar
from datetime import date

import numpy as np
import pandas as pd

from ingestion.generate.config import ORDER_INTENSITY, GeneratorConfig
from ingestion.generate.reference import (
    LINES_PER_ORDER_WEIGHTS,
    MONTH_SEASONALITY,
    ORDER_CHANNEL_WEIGHTS,
    ORDER_CHANNELS,
    ORDER_STATUS_WEIGHTS,
    ORDER_STATUSES,
    PRICE_BOOK,
    PROMO_DISCOUNT_LIFT,
    PROMO_MONTHS,
    SEGMENT_DISCOUNT,
    SEGMENT_ORDER_LAMBDA,
    SEGMENT_QUANTITY,
    SEGMENT_RETENTION,
    SEGMENTS,
)

# A customer can place at most this many orders in one month.
MAX_ORDERS_PER_MONTH = 4
# Ceiling on the monthly activity probability, so no cohort is certain to buy.
MAX_ACTIVITY_PROBABILITY = 0.95
# Popularity follows a Zipf-like curve: a few products carry most of the volume.
POPULARITY_EXPONENT = 0.85

ORDER_COLUMNS = [
    "order_id",
    "customer_id",
    "order_date",
    "order_timestamp",
    "territory_id",
    "country_code",
    "currency_code",
    "order_channel",
    "discount_pct",
    "order_status",
    "record_created_at",
]

ORDER_LINE_COLUMNS = [
    "order_line_id",
    "order_id",
    "line_number",
    "product_id",
    "quantity",
    "unit_price_local",
    "gross_amount_local",
    "discount_amount_local",
    "net_amount_local",
]


def _activity_probabilities(segments: np.ndarray, max_tenure: int) -> np.ndarray:
    """Monthly order propensity by months-since-acquisition, one row per customer."""
    k = np.arange(max_tenure)
    curves = {
        seg: SEGMENT_RETENTION[seg]["p0"]
        * (
            SEGMENT_RETENTION[seg]["plateau"]
            + (1.0 - SEGMENT_RETENTION[seg]["plateau"]) * np.exp(-k / SEGMENT_RETENTION[seg]["tau"])
        )
        for seg in SEGMENTS
    }
    return np.vstack([curves[seg] for seg in segments])


def _lifetimes(rng: np.random.Generator, segments: np.ndarray) -> np.ndarray:
    """Months until each customer churns for good."""
    means = np.array([SEGMENT_RETENTION[s]["mean_life"] for s in segments])
    return np.maximum(1, np.round(rng.exponential(means)).astype(int))


def generate_orders(
    config: GeneratorConfig,
    customers: pd.DataFrame,
    territory_timeline: pd.DataFrame,
    price_history: pd.DataFrame,
    products: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return ``(orders, order_lines)`` with line prices in local currency."""
    rng = config.rng("orders")
    line_rng = config.rng("lines")

    month_starts = config.month_starts
    n_months = config.n_months
    signup = pd.to_datetime(customers["signup_date"])
    segments = customers["segment"].to_numpy()

    # --- monthly activity matrix ------------------------------------------
    # Absolute month arithmetic, so customers acquired before the order window
    # already carry positive tenure on the window's first day.
    signup_abs = (signup.dt.year * 12 + signup.dt.month).to_numpy()
    window_abs = np.array([m.year * 12 + m.month for m in month_starts])
    tenure = window_abs[None, :] - signup_abs[:, None]

    max_tenure = int(tenure.max()) + 1
    decay = _activity_probabilities(segments, max_tenure)
    # decay is indexed by tenure, so gather along each customer's own row.
    probs = np.take_along_axis(decay, np.clip(tenure, 0, max_tenure - 1), axis=1)

    seasonality = np.array([MONTH_SEASONALITY[m.month] for m in month_starts])
    probs = probs * seasonality[None, :] * ORDER_INTENSITY
    probs = np.clip(probs, 0.0, MAX_ACTIVITY_PROBABILITY)

    alive = (tenure >= 0) & (tenure <= _lifetimes(rng, segments)[:, None])
    active = (rng.random((len(customers), n_months)) < probs) & alive
    # A customer acquired inside the window always orders in their signup month:
    # that order is the acquisition event.
    active |= tenure == 0

    cust_pos, month_pos = np.nonzero(active)
    order_counts = 1 + rng.poisson(np.array([SEGMENT_ORDER_LAMBDA[s] for s in segments])[cust_pos])
    order_counts = np.clip(order_counts, 1, MAX_ORDERS_PER_MONTH)

    cust_pos = np.repeat(cust_pos, order_counts)
    month_pos = np.repeat(month_pos, order_counts)
    n_orders = len(cust_pos)

    # --- order attributes --------------------------------------------------
    order_dates = _dates_within_months(rng, month_starts, month_pos, config.end_date)
    keep = order_dates >= signup.dt.date.to_numpy()[cust_pos]
    cust_pos, month_pos, order_dates = cust_pos[keep], month_pos[keep], order_dates[keep]
    n_orders = len(cust_pos)

    order_sort = np.argsort(order_dates, kind="stable")
    cust_pos = cust_pos[order_sort]
    month_pos = month_pos[order_sort]
    order_dates = order_dates[order_sort]

    order_ids = np.array([f"ORD{i:07d}" for i in range(1, n_orders + 1)])
    order_segments = segments[cust_pos]
    calendar_months = np.array([month_starts[m].month for m in month_pos])

    discount_low = np.array([SEGMENT_DISCOUNT[s][0] for s in order_segments])
    discount_high = np.array([SEGMENT_DISCOUNT[s][1] for s in order_segments])
    discount_pct = rng.uniform(discount_low, discount_high)
    in_promo = np.isin(calendar_months, PROMO_MONTHS)
    discount_pct = np.where(
        in_promo,
        discount_pct + rng.uniform(*PROMO_DISCOUNT_LIFT, size=n_orders),
        discount_pct,
    )
    discount_pct = np.round(np.clip(discount_pct, 0.0, 0.60), 4)

    seconds = rng.integers(8 * 3600, 22 * 3600, size=n_orders)
    order_timestamps = pd.to_datetime(order_dates) + pd.to_timedelta(seconds, unit="s")
    # Records normally land within hours of the order; the dirty-data pass skews a
    # slice of these into genuinely late arrivals.
    record_created_at = order_timestamps + pd.to_timedelta(
        rng.integers(5, 36 * 60, size=n_orders), unit="m"
    )

    orders = pd.DataFrame(
        {
            "order_id": order_ids,
            "customer_id": customers["customer_id"].to_numpy()[cust_pos],
            "order_date": [d.isoformat() for d in order_dates],
            "order_timestamp": order_timestamps.strftime("%Y-%m-%d %H:%M:%S"),
            "order_channel": rng.choice(
                ORDER_CHANNELS, size=n_orders, p=np.array(ORDER_CHANNEL_WEIGHTS)
            ),
            "discount_pct": discount_pct,
            "order_status": rng.choice(
                ORDER_STATUSES, size=n_orders, p=np.array(ORDER_STATUS_WEIGHTS)
            ),
            "record_created_at": record_created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }
    )

    orders = _attach_territory_as_of(orders, territory_timeline)
    order_lines = _generate_lines(config, line_rng, orders, order_segments, products, price_history)
    return orders[ORDER_COLUMNS], order_lines


def _dates_within_months(
    rng: np.random.Generator,
    month_starts: list[date],
    month_pos: np.ndarray,
    end_date: date,
) -> np.ndarray:
    """A uniform day inside each order's month, never past the end of the span."""
    lengths = np.array([calendar.monthrange(m.year, m.month)[1] for m in month_starts])
    starts = np.array([m.toordinal() for m in month_starts])
    day_offsets = (rng.random(len(month_pos)) * lengths[month_pos]).astype(int)
    ordinals = np.minimum(starts[month_pos] + day_offsets, end_date.toordinal())
    return np.array([date.fromordinal(int(o)) for o in ordinals])


def _attach_territory_as_of(orders: pd.DataFrame, territory_timeline: pd.DataFrame) -> pd.DataFrame:
    """Stamp each order with the territory/currency in force on its order date."""
    left = orders.copy()
    left["_order_dt"] = pd.to_datetime(left["order_date"])
    left = left.sort_values("_order_dt", kind="stable")
    right = territory_timeline.sort_values("valid_from", kind="stable")

    merged = pd.merge_asof(
        left,
        right,
        left_on="_order_dt",
        right_on="valid_from",
        by="customer_id",
        direction="backward",
    )
    merged = merged.sort_values("order_id", kind="stable").reset_index(drop=True)
    return merged.drop(columns=["_order_dt", "valid_from"])


def _generate_lines(
    config: GeneratorConfig,
    rng: np.random.Generator,
    orders: pd.DataFrame,
    order_segments: np.ndarray,
    products: pd.DataFrame,
    price_history: pd.DataFrame,
) -> pd.DataFrame:
    """Explode orders into lines and price each at the cost/price valid that day."""
    n_orders = len(orders)
    line_counts = rng.choice(
        np.arange(1, len(LINES_PER_ORDER_WEIGHTS) + 1),
        size=n_orders,
        p=np.array(LINES_PER_ORDER_WEIGHTS),
    )
    order_pos = np.repeat(np.arange(n_orders), line_counts)
    n_lines = len(order_pos)
    line_number = _line_numbers(line_counts)

    # Zipf-like popularity over a fixed random permutation of the catalogue.
    n_products = len(products)
    popularity = 1.0 / np.power(np.arange(1, n_products + 1), POPULARITY_EXPONENT)
    popularity /= popularity.sum()
    catalogue_order = rng.permutation(n_products)
    product_pos = catalogue_order[rng.choice(n_products, size=n_lines, p=popularity)]

    segments_per_line = order_segments[order_pos]
    quantity = _quantities(rng, segments_per_line)

    lines = pd.DataFrame(
        {
            "order_id": orders["order_id"].to_numpy()[order_pos],
            "line_number": line_number,
            "product_id": products["product_id"].to_numpy()[product_pos],
            "quantity": quantity,
            "_order_date": pd.to_datetime(orders["order_date"].to_numpy()[order_pos]),
            "_currency": orders["currency_code"].to_numpy()[order_pos],
            "_discount_pct": orders["discount_pct"].to_numpy()[order_pos],
        }
    )

    lines = _apply_prices(lines, price_history)

    multiplier = lines["_currency"].map(PRICE_BOOK).to_numpy()
    unit_price_local = np.round(lines["list_price_usd"].to_numpy() * multiplier, 2)
    gross = np.round(unit_price_local * lines["quantity"].to_numpy(), 2)
    discount = np.round(gross * lines["_discount_pct"].to_numpy(), 2)

    lines["order_line_id"] = [
        f"{oid}-{ln}" for oid, ln in zip(lines["order_id"], lines["line_number"], strict=True)
    ]
    lines["unit_price_local"] = unit_price_local
    lines["gross_amount_local"] = gross
    lines["discount_amount_local"] = discount
    lines["net_amount_local"] = np.round(gross - discount, 2)
    return lines[ORDER_LINE_COLUMNS].reset_index(drop=True)


def _line_numbers(line_counts: np.ndarray) -> np.ndarray:
    """1..n within each order, without a Python loop."""
    total = int(line_counts.sum())
    offsets = np.repeat(np.cumsum(line_counts) - line_counts, line_counts)
    return np.arange(total) - offsets + 1


def _quantities(rng: np.random.Generator, segments: np.ndarray) -> np.ndarray:
    mu = np.array([SEGMENT_QUANTITY[s]["mu"] for s in segments])
    sigma = np.array([SEGMENT_QUANTITY[s]["sigma"] for s in segments])
    cap = np.array([SEGMENT_QUANTITY[s]["cap"] for s in segments])
    draw = np.round(rng.lognormal(mu, sigma)).astype(int)
    return np.clip(draw, 1, cap)


def _apply_prices(lines: pd.DataFrame, price_history: pd.DataFrame) -> pd.DataFrame:
    """Join the price period covering each line's order date."""
    history = price_history.copy()
    history["valid_from"] = pd.to_datetime(history["valid_from"])
    history = history.sort_values("valid_from", kind="stable")

    left = lines.sort_values("_order_date", kind="stable")
    merged = pd.merge_asof(
        left,
        history[["product_id", "valid_from", "list_price_usd", "unit_cost_usd"]],
        left_on="_order_date",
        right_on="valid_from",
        by="product_id",
        direction="backward",
    )
    # A product ordered before its first price period would be unpriced; the
    # generator never does that, but fail loudly rather than write nulls.
    if merged["list_price_usd"].isna().any():
        missing = int(merged["list_price_usd"].isna().sum())
        raise ValueError(f"{missing} order lines have no price period covering the order date")
    return merged
