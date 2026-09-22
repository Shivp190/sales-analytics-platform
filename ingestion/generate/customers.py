"""Customer base, plus the forward change log that gives Phase 5 real SCD2 history.

``customers.csv`` records each customer's state **as at signup**.
``customer_changes.csv`` records every subsequent segment or territory move.
State as-of any date is the signup row plus all changes with
``changed_at <= date`` — the ingestion layer materialises it that way, and
replaying the timeline is what lets ``dbt snapshot`` build genuine history
rather than a single version per customer.
"""

from __future__ import annotations

import calendar
import unicodedata
from datetime import date, timedelta

import numpy as np
import pandas as pd

from ingestion.generate.config import GeneratorConfig
from ingestion.generate.reference import (
    ACQUISITION_CHANNELS,
    ANNUAL_GROWTH_RATE,
    CHANNEL_WEIGHTS_BY_SEGMENT,
    COUNTRY_LOCALES,
    MONTH_SEASONALITY,
    SEGMENT_WEIGHTS,
    SEGMENTS,
    TERRITORIES,
    TERRITORY_WEIGHTS,
)

# Share of customers who change segment or territory mid-period (PLAN.md: ~5%).
CHANGE_SHARE = 0.05
# A change needs this much tenure before it can happen.
MIN_TENURE_DAYS = 90

EMAIL_DOMAINS = (
    "example.com",
    "example.net",
    "mailbox.test",
    "corp.example",
    "inbox.example",
)

CUSTOMER_COLUMNS = [
    "customer_id",
    "first_name",
    "last_name",
    "email",
    "company_name",
    "signup_date",
    "segment",
    "acquisition_channel",
    "territory_id",
    "country_code",
]

CHANGE_COLUMNS = [
    "change_id",
    "customer_id",
    "changed_at",
    "field_name",
    "old_value",
    "new_value",
]

TIMELINE_COLUMNS = ["customer_id", "valid_from", "territory_id", "country_code", "currency_code"]

_TERRITORY_BY_ID = {t[0]: t for t in TERRITORIES}


# Characters NFKD leaves alone because they are letters in their own right.
_TRANSLITERATIONS = str.maketrans(
    {"ß": "ss", "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "đ": "d", "ł": "l", "þ": "th"}
)


def _ascii_slug(value: str) -> str:
    """Transliterate to ASCII the way real signup forms do (Jäntsch -> jantsch)."""
    decomposed = unicodedata.normalize("NFKD", value.translate(_TRANSLITERATIONS))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(ch for ch in stripped.lower() if ch.isalnum())


def _email_for(first_name: str, last_name: str, index: int, domain: str) -> str:
    return f"{_ascii_slug(first_name)}.{_ascii_slug(last_name)}{index}@{domain}"


def _acquisition_weights(config: GeneratorConfig) -> np.ndarray:
    """Monthly signup weights across the acquisition span.

    Compound growth with the Q4 lift on top. This is the only place annual
    growth enters the model — order volume growth follows from it.
    """
    weights = np.array(
        [
            (1.0 + ANNUAL_GROWTH_RATE) ** (i / 12.0) * MONTH_SEASONALITY[m.month]
            for i, m in enumerate(config.acquisition_month_starts)
        ]
    )
    return weights / weights.sum()


def _day_in_month(rng: np.random.Generator, month_start: date, end_date: date) -> date:
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    latest = min(month_start.replace(day=last_day), end_date)
    span = (latest - month_start).days
    return month_start + timedelta(days=int(rng.integers(0, span + 1)))


def generate_customers(
    config: GeneratorConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return ``(customers, changes, territory_timeline)``.

    The timeline is not written to CSV; the order generator uses it to stamp each
    order with the territory and currency in force on the order date.
    """
    rng = config.rng("customers")
    change_rng = config.rng("changes")
    fakers = {
        country: config.faker("customers", locale) for country, locale in COUNTRY_LOCALES.items()
    }

    n = config.n_customers
    acquisition_months = config.acquisition_month_starts
    month_counts = rng.multinomial(n, _acquisition_weights(config))

    territory_ids = list(TERRITORY_WEIGHTS)
    territory_probs = np.array([TERRITORY_WEIGHTS[t] for t in territory_ids])
    segment_probs = np.array([SEGMENT_WEIGHTS[s] for s in SEGMENTS])

    records: list[dict[str, object]] = []
    customer_index = 0

    for month_start, count in zip(acquisition_months, month_counts, strict=True):
        for _ in range(int(count)):
            customer_index += 1
            customer_id = f"C{customer_index:06d}"
            signup = _day_in_month(rng, month_start, config.end_date)
            segment = str(rng.choice(SEGMENTS, p=segment_probs))
            territory_id = str(rng.choice(territory_ids, p=territory_probs))
            country_code = _TERRITORY_BY_ID[territory_id][2]

            channel_weights = CHANNEL_WEIGHTS_BY_SEGMENT[segment]
            channel = str(
                rng.choice(
                    ACQUISITION_CHANNELS,
                    p=np.array([channel_weights[c] for c in ACQUISITION_CHANNELS]),
                )
            )

            fake = fakers[country_code]
            first_name = fake.first_name()
            last_name = fake.last_name()
            domain = str(rng.choice(EMAIL_DOMAINS))
            email = _email_for(first_name, last_name, customer_index, domain)
            # Only business segments carry a company name.
            company = fake.company() if segment in ("SMB", "Enterprise") else ""

            records.append(
                {
                    "customer_id": customer_id,
                    "first_name": first_name,
                    "last_name": last_name,
                    "email": email,
                    "company_name": company,
                    "signup_date": signup.isoformat(),
                    "segment": segment,
                    "acquisition_channel": channel,
                    "territory_id": territory_id,
                    "country_code": country_code,
                }
            )

    customers = pd.DataFrame.from_records(records, columns=CUSTOMER_COLUMNS)
    changes = _generate_changes(config, customers, change_rng)
    timeline = _build_territory_timeline(customers, changes)
    return customers, changes, timeline


def _generate_changes(
    config: GeneratorConfig, customers: pd.DataFrame, rng: np.random.Generator
) -> pd.DataFrame:
    """Segment upgrades and territory moves for ~5% of the base."""
    signup = pd.to_datetime(customers["signup_date"]).dt.date
    eligible = customers.loc[signup <= config.end_date - timedelta(days=MIN_TENURE_DAYS + 30)]
    if eligible.empty:
        return pd.DataFrame(columns=CHANGE_COLUMNS)

    n_changing = max(1, round(len(customers) * CHANGE_SHARE))
    n_changing = min(n_changing, len(eligible))
    picked = eligible.iloc[np.sort(rng.choice(len(eligible), size=n_changing, replace=False))]

    territory_ids = [t[0] for t in TERRITORIES]
    rows: list[dict[str, object]] = []
    change_index = 0

    for row in picked.itertuples(index=False):
        current_segment = row.segment
        current_territory = row.territory_id
        signup_date = date.fromisoformat(row.signup_date)
        earliest = signup_date + timedelta(days=MIN_TENURE_DAYS)
        # A minority of customers move twice.
        n_changes = 1 if rng.random() < 0.82 else 2
        cursor = earliest

        for _ in range(n_changes):
            available = (config.end_date - cursor).days
            if available <= 15:
                break
            changed_on = cursor + timedelta(days=int(rng.integers(15, available + 1)))
            change_index += 1

            if rng.random() < 0.60:
                new_segment = _next_segment(current_segment, rng)
                if new_segment == current_segment:
                    change_index -= 1
                    cursor = changed_on
                    continue
                rows.append(
                    {
                        "change_id": f"CHG{change_index:06d}",
                        "customer_id": row.customer_id,
                        "changed_at": changed_on.isoformat(),
                        "field_name": "segment",
                        "old_value": current_segment,
                        "new_value": new_segment,
                    }
                )
                current_segment = new_segment
            else:
                new_territory = _next_territory(current_territory, territory_ids, rng)
                rows.append(
                    {
                        "change_id": f"CHG{change_index:06d}",
                        "customer_id": row.customer_id,
                        "changed_at": changed_on.isoformat(),
                        "field_name": "territory_id",
                        "old_value": current_territory,
                        "new_value": new_territory,
                    }
                )
                current_territory = new_territory
            cursor = changed_on

    return pd.DataFrame.from_records(rows, columns=CHANGE_COLUMNS)


def _next_segment(current: str, rng: np.random.Generator) -> str:
    """Mostly upgrades, occasionally a downgrade."""
    upgrade = {"Consumer": "SMB", "SMB": "Enterprise", "Enterprise": "Enterprise"}
    downgrade = {"Enterprise": "SMB", "SMB": "Consumer", "Consumer": "Consumer"}
    return upgrade[current] if rng.random() < 0.78 else downgrade[current]


def _next_territory(current: str, territory_ids: list[str], rng: np.random.Generator) -> str:
    """Prefer a move inside the same country; sometimes relocate abroad."""
    current_country = _TERRITORY_BY_ID[current][2]
    same_country = [
        t for t in territory_ids if _TERRITORY_BY_ID[t][2] == current_country and t != current
    ]
    if same_country and rng.random() < 0.70:
        return str(rng.choice(same_country))
    other = [t for t in territory_ids if t != current]
    return str(rng.choice(other))


def _build_territory_timeline(customers: pd.DataFrame, changes: pd.DataFrame) -> pd.DataFrame:
    """One row per (customer, territory period), starting at signup."""
    base = customers[["customer_id", "signup_date", "territory_id"]].rename(
        columns={"signup_date": "valid_from"}
    )
    if not changes.empty:
        moves = changes.loc[changes["field_name"] == "territory_id"]
        moves = moves[["customer_id", "changed_at", "new_value"]].rename(
            columns={"changed_at": "valid_from", "new_value": "territory_id"}
        )
        timeline = pd.concat([base, moves], ignore_index=True)
    else:
        timeline = base.copy()

    timeline["country_code"] = timeline["territory_id"].map(lambda t: _TERRITORY_BY_ID[t][2])
    timeline["currency_code"] = timeline["territory_id"].map(lambda t: _TERRITORY_BY_ID[t][5])
    timeline["valid_from"] = pd.to_datetime(timeline["valid_from"])
    return (
        timeline[TIMELINE_COLUMNS]
        .sort_values(["valid_from", "customer_id"], kind="stable")
        .reset_index(drop=True)
    )
