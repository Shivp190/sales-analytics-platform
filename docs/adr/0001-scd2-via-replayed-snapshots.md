# ADR-0001: SCD2 history from a replayed loader timeline

- **Status:** Accepted
- **Date:** 2026-09-22

## Context

The warehouse tracks customer segment and territory as Slowly Changing
Dimensions of Type 2, so that revenue lands in the segment a customer actually
held when the order was placed rather than the one they hold today. That needs a
version history, and the shape of the source decides how to get one.

`raw.customers` holds exactly one point in time. The loader materialises it from
`customers.csv` (state as at signup) plus `customer_changes.csv` applied
forward, and each load replaces the last. A single load followed by a single
`dbt snapshot` would therefore give every customer exactly one version — and the
SCD2 tests would all pass, while proving nothing.

Two further constraints matter:

- dbt's `check` strategy stamps `dbt_valid_from` with `snapshot_get_time()`.
  Any loop that builds history quickly would date every version to the same
  afternoon, which is useless to a fact join on order date.
- The project must stay reproducible from an empty database, so history cannot
  depend on the warehouse having been running for three years.

## Decision

Build history by **replaying the loader timeline**, and date it with the
business date rather than the clock.

`make replay` walks the warehouse window month by month. At each step it reloads
`raw.customers` as of that date (`ingest csv --only customers --as-of <date>`)
and runs `dbt snapshot` with `--vars '{snapshot_as_of: <date>}'`. The snapshots
set `updated_at` from that var, which dbt's check strategy renders directly into
the snapshot query in place of the clock, so each version is dated to when the
change actually happened. Outside a replay the var is unset and `updated_at`
falls back to the run date, so a plain `dbt build` still works.

`int_customer_versions` then anchors each customer's first version to their
`signup_date` and closes every range against the next, which makes coverage
gapless from signup to a far-future sentinel.

`make replay` runs inside `make all`, so a clone gets real history rather than a
degenerate single version.

Products are different and are handled differently. `product_price_history.csv`
already carries list price and unit cost as dated `[valid_from, valid_to)`
periods, so the price timeline needs no snapshot at all. `snap_products` tracks
only catalogue attributes, and `int_product_versions` merges the two timelines by
splitting on the boundaries of both.

## Alternatives considered

**Reconstruct history directly from the change log.** `stg_customer_changes` has
every change with an exact date, so the whole timeline could be rebuilt in SQL
with no snapshot and no replay — faster, and dated to the day rather than the
month. It was rejected because it models the wrong thing: it assumes the source
will always hand over a complete, correctly-dated change log. Most sources do
not, which is exactly why `dbt snapshot` exists. Replay exercises the mechanism
a production warehouse actually relies on, and the change log remains as the
thing the result is *tested against* rather than built from.

**Timestamp strategy on an `as_of` column emitted by the loader.** Clean in
principle, but the as-of date is a property of the load, not of the customer, so
every replay step would look like an update to every row and the snapshot would
grow by 8,000 rows a step.

**Override `snapshot_get_time()` in a project macro.** Works, and was the first
approach tried. Configuring `updated_at` is narrower — it changes one snapshot's
behaviour rather than every snapshot in the project — and needs no override of
package internals.

**Accept one version per customer.** Rejected: it makes the entire dimensional
design decorative, and Phase 6's "join the version valid at transaction time"
would be indistinguishable from a plain current-state join.

## Consequences

Changes are observed at **month-end granularity**. A segment change on the 10th
becomes a new version dated the 31st, and orders placed in between are attributed
to the prior version. This is the honest reading of a warehouse that snapshots
monthly, and it is why the reconciliation test in `tests/test_dimensions.py`
groups the change log by month before comparing counts. `REPLAY_STEP_MONTHS`
trades granularity against runtime if that ever needs to change.

Changes dated **before the window opens** fold into version one. Customers sign
up from 2020 but replay starts at `warehouse_start_date`, so the first version
carries the state as at the first step. No orders exist before the window, so
nothing downstream is affected.

`make all` is about three minutes slower, dominated by dbt process startup across
44 steps rather than by the loading itself — which is why `ingest csv` grew an
`--only` filter, so each step reloads 8,000 customer rows instead of a quarter of
a million.

Re-running `make replay` drops and rebuilds the snapshot tables. That is
deliberate: replaying onto existing history would interleave past-dated versions
with present ones. It also means the snapshots are derived state, not a system of
record — everything is reproducible from the CSVs and the change log.
