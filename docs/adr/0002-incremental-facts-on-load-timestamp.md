# ADR-0002: Incremental facts keyed on the load timestamp

- **Status:** Accepted
- **Date:** 2026-09-23

## Context

`fact_sales` and `fact_returns` are incremental models. Every incremental model
needs a predicate that answers "which source rows are new since the last run?",
and the obvious candidate — the business date — is wrong here.

Orders do not arrive in order date sequence. The generator injects two kinds of
lateness deliberately:

- **Late records.** ~1.2% of orders have `record_created_at` pushed 31–90 days
  past the order date, flagged by `stg_orders.is_late_arriving`.
- **Late batches.** `--late-batch` withholds 1.5% of orders into
  `orders_late.csv` / `order_lines_late.csv`, loaded separately with
  `ingest csv --include-delta`.

A filter of `where order_date > (select max(order_date) from {{ this }})` would
skip both: their order dates are already below the high-water mark the moment
they land. The rows would never enter the fact, no test would fail, and the
totals would simply be quietly low.

There is a second, less obvious case. A return whose order line is in a withheld
batch is rejected by staging as an orphan — `base_returns` cascades the
rejection so it does not surface later as a referential failure. It sits outside
`stg_returns` until the batch lands, and throughout it keeps its **original**
load timestamp. On this dataset 239 returns are in that state.

## Decision

Both facts carry `warehouse_loaded_at` and filter on it.

For `fact_sales` it is `greatest(line.loaded_at, order.loaded_at)`, applied
**after** the join rather than to either source alone: a row is new to the fact
if either the line or its order header arrived since the last run.

For `fact_returns` it is `greatest(return.loaded_at, sale.warehouse_loaded_at)`.
This is the part that matters. Filtering on the return's own `loaded_at` would
permanently miss those 239 returns — their timestamp is old, and the event that
made them eligible was the *sale* arriving, not the return. Watching the sale's
timestamp picks them up on the next run.

`make verify-incremental` proves the whole arrangement: generate with a withheld
batch, load the main files, build, load the delta, run incrementally, then full
refresh and compare. Row counts and money must match to the cent, and the
comparison raises inside Postgres so a mismatch fails the target.

## Alternatives considered

**Filter on `order_date`.** Simple, and wrong for exactly the data this project
goes out of its way to generate. Rejected.

**Filter on `record_created_at`.** Closer — it is when the source system learned
of the order — but it is a property of the *source*, not of the warehouse. A
reload of an unchanged file would not advance it, and it says nothing about when
a row became visible to dbt.

**Table materialisation, rebuilt every run.** Correct by construction and, at
this scale, fast: the full refresh takes about two seconds. Rejected because
demonstrating the incremental pattern — including its failure modes — is a
stated goal of the project, and the pattern stops being optional at a scale this
dataset is a stand-in for.

**`insert_overwrite` on a date partition.** Postgres has no native support, and
it would reintroduce the late-arrival problem partition by partition.

## Consequences

The predicate depends on `_loaded_at` being set correctly by the loader, which
is already the case and already tested (`tests/test_load.py`).

`warehouse_loaded_at` is a real column on both facts, which makes the high-water
mark inspectable — `select max(warehouse_loaded_at) from marts.fact_sales`
answers "how current is this table?" without reading dbt's state.

Reprocessing history means `--full-refresh`. There is no partial rewind, because
the predicate is monotonic. At this size that is a two-second operation.

A source file reloaded unchanged advances `_loaded_at` and so re-merges those
rows. The merge is idempotent on `order_line_id` / `return_id`, so the result is
unchanged — it just does more work than strictly necessary.

**A merge does not delete.** If a row stops qualifying upstream — a quantity
turns negative and staging rejects it, say — the fact keeps the version it
already merged. `make dq-breakage` demonstrates this directly: corrupting 80
order lines leaves 79 fact rows pointing at lines that no longer exist in
staging, and the `relationships` test on `fact_sales.order_line_id` is what
catches it. The fix is `--full-refresh`, which at this size costs two seconds.

This is a property of every merge-based incremental model, not of this one, but
it is the failure mode most likely to be mistaken for a bug in the data. It is
caught rather than prevented deliberately: an incremental model that also
reconciled deletions would need to scan the whole source every run, which is the
thing being avoided.

**An in-place correction to `raw` is invisible** until the load timestamp moves.
An `UPDATE` that leaves `_loaded_at` alone will not be picked up, because the
predicate has already passed that watermark. Real deliveries always carry a new
timestamp, so this only bites when someone edits `raw` by hand — which is why
`docker/checks/dq_breakage.sql` advances the timestamps it touches, and says so.
