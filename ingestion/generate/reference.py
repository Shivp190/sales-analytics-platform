"""Static reference data: the business's geography, catalogue taxonomy, and the
behavioural constants that shape the demand model.

Kept in one place so the realism knobs are reviewable without reading the
generation code.
"""

from __future__ import annotations

from typing import Final

# --- Geography: country -> region -> sales territory ------------------------
# Grain is the sales territory, the finest level; dim_region rolls it up.
# (territory_id, sales_territory, country_code, country_name, region, currency_code)
TERRITORIES: Final[tuple[tuple[str, str, str, str, str, str], ...]] = (
    ("T-US-W", "US West", "US", "United States", "North America", "USD"),
    ("T-US-C", "US Central", "US", "United States", "North America", "USD"),
    ("T-US-E", "US East", "US", "United States", "North America", "USD"),
    ("T-CA", "Canada", "CA", "Canada", "North America", "CAD"),
    ("T-MX", "Mexico", "MX", "Mexico", "Latin America", "MXN"),
    ("T-UK", "United Kingdom", "UK", "United Kingdom", "EMEA", "GBP"),
    ("T-DE", "DACH", "DE", "Germany", "EMEA", "EUR"),
)

# Where customers are acquired. US-weighted, as befits a US-headquartered business.
TERRITORY_WEIGHTS: Final[dict[str, float]] = {
    "T-US-W": 0.22,
    "T-US-C": 0.16,
    "T-US-E": 0.24,
    "T-CA": 0.11,
    "T-MX": 0.08,
    "T-UK": 0.11,
    "T-DE": 0.08,
}

# Faker locale per country, so names and addresses look local.
COUNTRY_LOCALES: Final[dict[str, str]] = {
    "US": "en_US",
    "CA": "en_CA",
    "MX": "es_MX",
    "UK": "en_GB",
    "DE": "de_DE",
}

# Local price book: list_price_usd * multiplier = local shelf price. Deliberately
# NOT an FX rate — real businesses set local prices and let them drift from spot.
# dbt converts back to USD using the real ECB rate for the order date.
PRICE_BOOK: Final[dict[str, float]] = {
    "USD": 1.00,
    "CAD": 1.32,
    "MXN": 18.50,
    "GBP": 0.82,
    "EUR": 0.95,
}

# --- Catalogue taxonomy -----------------------------------------------------
CATEGORY_TREE: Final[dict[str, tuple[str, ...]]] = {
    "Electronics": ("Laptops", "Monitors", "Audio", "Peripherals"),
    "Apparel": ("Outerwear", "Footwear", "Tops", "Bottoms"),
    "Furniture": ("Desks", "Chairs", "Storage", "Lighting"),
    "Accessories": ("Bags", "Cases", "Cables", "Chargers"),
    "Office Supplies": ("Paper", "Writing", "Organization", "Printing"),
}

CATEGORY_WEIGHTS: Final[dict[str, float]] = {
    "Electronics": 0.26,
    "Apparel": 0.22,
    "Furniture": 0.14,
    "Accessories": 0.20,
    "Office Supplies": 0.18,
}

# Typical USD list price band per category, and the gross margin band that sets
# unit_cost. Margins differ enough by category that the KPI layer shows contrast.
CATEGORY_PRICE_BANDS: Final[dict[str, tuple[float, float]]] = {
    "Electronics": (79.0, 2400.0),
    "Apparel": (19.0, 320.0),
    "Furniture": (89.0, 1800.0),
    "Accessories": (9.0, 180.0),
    "Office Supplies": (4.0, 120.0),
}

CATEGORY_MARGIN_BANDS: Final[dict[str, tuple[float, float]]] = {
    "Electronics": (0.18, 0.34),
    "Apparel": (0.42, 0.62),
    "Furniture": (0.30, 0.48),
    "Accessories": (0.38, 0.58),
    "Office Supplies": (0.28, 0.45),
}

BRANDS: Final[tuple[str, ...]] = (
    "Northwind",
    "Contoso",
    "Fabrikam",
    "Lakeshore",
    "Ridgeline",
    "Aventine",
    "Halcyon",
    "Ironwood",
    "Meridian",
    "Cobalt Row",
    "Hawthorne",
    "Pinewright",
)

PRICE_CHANGE_REASONS: Final[tuple[str, ...]] = (
    "annual_price_review",
    "supplier_cost_change",
    "promotional_repricing",
    "currency_adjustment",
)

# --- Customers --------------------------------------------------------------
SEGMENTS: Final[tuple[str, ...]] = ("Consumer", "SMB", "Enterprise")
SEGMENT_WEIGHTS: Final[dict[str, float]] = {
    "Consumer": 0.62,
    "SMB": 0.28,
    "Enterprise": 0.10,
}

ACQUISITION_CHANNELS: Final[tuple[str, ...]] = (
    "Organic Search",
    "Paid Search",
    "Email",
    "Referral",
    "Social",
    "Partner",
    "Direct",
    "Trade Show",
)

# Channel mix differs by segment: enterprise arrives via partners and events,
# consumers via search and social.
CHANNEL_WEIGHTS_BY_SEGMENT: Final[dict[str, dict[str, float]]] = {
    "Consumer": {
        "Organic Search": 0.26,
        "Paid Search": 0.22,
        "Email": 0.12,
        "Referral": 0.10,
        "Social": 0.20,
        "Partner": 0.02,
        "Direct": 0.07,
        "Trade Show": 0.01,
    },
    "SMB": {
        "Organic Search": 0.22,
        "Paid Search": 0.18,
        "Email": 0.14,
        "Referral": 0.16,
        "Social": 0.08,
        "Partner": 0.10,
        "Direct": 0.08,
        "Trade Show": 0.04,
    },
    "Enterprise": {
        "Organic Search": 0.10,
        "Paid Search": 0.06,
        "Email": 0.10,
        "Referral": 0.18,
        "Social": 0.02,
        "Partner": 0.28,
        "Direct": 0.10,
        "Trade Show": 0.16,
    },
}

# --- Demand model constants -------------------------------------------------
# Retention has two parts. Within a customer's life, monthly order propensity
# decays from p0 towards a plateau:
#     p(k) = p0 * (plateau + (1 - plateau) * exp(-k / tau))
# and the customer stops entirely after a lifetime drawn from an exponential
# with mean ``mean_life`` months.
#
# The hard lifetime matters: an everlasting floor would mean every customer ever
# acquired keeps ordering forever, so the active base — and therefore revenue —
# would compound far faster than the 12-18% YoY PLAN.md calls for. Real
# customers churn, and churn is what lets the business reach a steady state
# where order growth tracks acquisition growth.
SEGMENT_RETENTION: Final[dict[str, dict[str, float]]] = {
    "Consumer": {"p0": 0.30, "tau": 8.0, "plateau": 0.35, "mean_life": 14.0},
    "SMB": {"p0": 0.42, "tau": 14.0, "plateau": 0.45, "mean_life": 26.0},
    "Enterprise": {"p0": 0.62, "tau": 22.0, "plateau": 0.60, "mean_life": 44.0},
}

# Extra orders beyond the first in an active month: 1 + Poisson(lambda).
SEGMENT_ORDER_LAMBDA: Final[dict[str, float]] = {
    "Consumer": 0.18,
    "SMB": 0.42,
    "Enterprise": 0.85,
}

# Line quantities: lognormal(mu, sigma) clipped to (1, cap).
SEGMENT_QUANTITY: Final[dict[str, dict[str, float]]] = {
    "Consumer": {"mu": 0.15, "sigma": 0.45, "cap": 3},
    "SMB": {"mu": 0.75, "sigma": 0.70, "cap": 10},
    "Enterprise": {"mu": 1.60, "sigma": 0.95, "cap": 40},
}

# Order-level discount band per segment; enterprise negotiates harder.
SEGMENT_DISCOUNT: Final[dict[str, tuple[float, float]]] = {
    "Consumer": (0.00, 0.05),
    "SMB": (0.00, 0.12),
    "Enterprise": (0.05, 0.25),
}

# Calendar seasonality multiplier, 1-indexed by month. Q4 is the peak.
MONTH_SEASONALITY: Final[dict[int, float]] = {
    1: 0.85,
    2: 0.82,
    3: 0.92,
    4: 0.95,
    5: 1.00,
    6: 0.98,
    7: 0.93,
    8: 0.95,
    9: 1.05,
    10: 1.20,
    11: 1.55,
    12: 1.45,
}

# Year-over-year growth. Applied to the *acquisition* rate only: the business
# grows by winning more customers, not by existing customers buying more each
# year. Once the base is mature, order volume growth tracks this rate.
ANNUAL_GROWTH_RATE: Final[float] = 0.15

# Promotional discount lift during the Black Friday / December window.
PROMO_MONTHS: Final[tuple[int, ...]] = (11, 12)
PROMO_DISCOUNT_LIFT: Final[tuple[float, float]] = (0.05, 0.15)

ORDER_CHANNELS: Final[tuple[str, ...]] = (
    "Web",
    "Mobile App",
    "Phone",
    "Field Sales",
    "Marketplace",
)
ORDER_CHANNEL_WEIGHTS: Final[tuple[float, ...]] = (0.44, 0.24, 0.09, 0.12, 0.11)

# Lines per order: weights over 1..6, mean ~3.08 -> ~185k lines at 60k orders.
LINES_PER_ORDER_WEIGHTS: Final[tuple[float, ...]] = (0.18, 0.22, 0.22, 0.18, 0.12, 0.08)

# --- Returns ----------------------------------------------------------------
# Probability that an order *line* is returned. These sit above PLAN.md's
# 6-12% band on purpose: the KPI in kpi_definitions is returned *units* over
# units sold, and partial returns make the unit rate land ~12% below the line
# rate. Calibrated so every category's unit return rate falls inside 6-12%.
CATEGORY_RETURN_RATE: Final[dict[str, float]] = {
    "Apparel": 0.135,
    "Electronics": 0.102,
    "Furniture": 0.091,
    "Accessories": 0.080,
    "Office Supplies": 0.070,
}

RETURN_REASONS: Final[tuple[str, ...]] = (
    "damaged_in_transit",
    "wrong_item_shipped",
    "not_as_described",
    "no_longer_needed",
    "quality_issue",
    "late_delivery",
)

# Reason mix differs by category: apparel is mostly fit/preference, furniture is
# mostly transit damage.
RETURN_REASON_WEIGHTS: Final[dict[str, tuple[float, ...]]] = {
    "Electronics": (0.16, 0.12, 0.18, 0.22, 0.24, 0.08),
    "Apparel": (0.06, 0.14, 0.30, 0.38, 0.06, 0.06),
    "Furniture": (0.34, 0.10, 0.20, 0.16, 0.14, 0.06),
    "Accessories": (0.14, 0.16, 0.24, 0.30, 0.10, 0.06),
    "Office Supplies": (0.12, 0.24, 0.16, 0.28, 0.10, 0.10),
}

ITEM_CONDITIONS: Final[tuple[str, ...]] = ("unopened", "opened", "used", "damaged")
ITEM_CONDITION_WEIGHTS: Final[tuple[float, ...]] = (0.42, 0.31, 0.16, 0.11)

# Return lag in days: shifted gamma, clipped into [1, 90].
RETURN_LAG_SHAPE: Final[float] = 2.2
RETURN_LAG_SCALE: Final[float] = 9.0
RETURN_LAG_MIN_DAYS: Final[int] = 1
RETURN_LAG_MAX_DAYS: Final[int] = 90

ORDER_STATUSES: Final[tuple[str, ...]] = ("completed", "shipped", "cancelled")
ORDER_STATUS_WEIGHTS: Final[tuple[float, ...]] = (0.93, 0.05, 0.02)
