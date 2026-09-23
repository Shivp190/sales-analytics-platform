# ADR-0003: Synthetic data, plus one real API

- **Status:** Accepted
- **Date:** 2026-09-21

## Context

An analytics engineering project needs data with three properties that rarely
coexist: enough volume and realism that the modelling decisions are genuine,
full control over its shape so the pipeline can be tested against known answers,
and freedom to publish it.

Public datasets fail at least one. The well-known retail sets are small, clean,
and have been modelled in a thousand tutorials — nothing in them forces a Type 2
dimension or an incremental fact. Scraped or purchased data cannot be committed.
Anonymised real data is neither anonymous enough to publish nor realistic enough
to be worth the risk.

## Decision

Generate the transactional data deterministically, and extract exchange rates
from a real API.

**The generator** (`ingestion/generate/`) produces ~8k customers, ~400 products,
~58k orders and ~178k order lines across 2023-01 to 2026-08, from a fixed seed.
Every run of the same seed produces byte-identical files, which is what lets a
test assert an exact row count rather than a range. It models the things the
warehouse then has to handle: Q4 seasonality, compounding growth, cohort
retention that decays, price and cost changes over time, customers who change
segment and territory mid-history, and returns whose rate varies by category.

**The defects are deliberate and documented.** Roughly 1.2% of rows carry
injected problems — duplicate order lines, inconsistent casing, missing emails,
negative quantities, orphan product ids, late-arriving records — and
`_injection_manifest.json` records the exact row ids of each. The staging layer's
rejected-row counts are reconciled against that manifest by
`tests/test_staging.py`, so "the cleaning works" is a proven statement rather
than an assumed one.

**FX rates come from Frankfurter**, the ECB's published reference rates. This is
the one genuinely external dependency, and it is there on purpose: it makes the
extract step real, with retries, backoff, pagination by year, and business-day
gaps that have to be carried forward. Prices are set from a fixed local price
book that deliberately drifts from spot, so converting to USD is genuinely the
warehouse's job rather than arithmetic the generator already did.

## Alternatives considered

**A public dataset.** Faster to start and impossible to steer. Nothing in
AdventureWorks or the Olist set requires SCD2, and the data quality is already
clean, so the rejected-rows pattern would have had nothing to reject.

**Faker with no demand model.** Produces rows, not a business. Revenue would not
grow, Q4 would not peak, cohorts would not decay — so every KPI would be a
constant plus noise, and the KPI layer would demonstrate nothing.

**Real data, anonymised.** Cannot be published, and anonymisation destroys
exactly the customer-level history the SCD2 work depends on.

**Mocking FX too.** Would remove the only real integration in the project.
Retries, timeouts and weekend gaps are a large part of what an extract step
actually is.

## Consequences

Determinism is load-bearing, so it is tested directly: the same seed must
produce identical files, and a different seed must not.
`tests/test_generate.py` asserts both.

CI depends on a third-party API being up. The client retries with backoff, and
the rates for a fixed historical window never change, so a failure is a
transient outage rather than a moving target. If it proves flaky the answer is a
committed fixture, not a mock — a mock would remove the thing being tested.

Scale is a parameter, and everything downstream had to learn that. CI runs at
5%, which is why the distribution checks scale their thresholds against the
`dataset_scale` var and why some switch off below half scale entirely — see
"Running CI at 5% scale" in [architecture.md](../architecture.md).

The numbers are not real, and every document that quotes them says so. Nobody
should read "$270,963,401.74 of revenue" as a claim about a business.
