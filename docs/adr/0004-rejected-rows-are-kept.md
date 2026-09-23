# ADR-0004: Bad rows are rejected, not dropped

- **Status:** Accepted
- **Date:** 2026-09-22

## Context

About 1.2% of generated rows carry deliberate defects. Two of them cannot be
cleaned into something usable: an order line with a negative quantity, and an
order line referencing a product id that is not in the catalogue. A quantity of
-5 is not a typo with a correct value hiding behind it, and an orphan product
cannot be invented.

Something has to happen to those rows before they reach a fact table. The usual
answer is a `where` clause in the staging model, which makes them disappear.

## Decision

Rows that fail a hard rule are routed to a `_rejected` model rather than
filtered away.

The rule lives in one place. `base_order_lines` and `base_returns` are ephemeral
models that type, deduplicate, and label each row with a `rejection_reason`.
`stg_order_lines` selects the rows where that is null; `stg_order_lines_rejected`
selects the rest. The two models cannot disagree about what counts as bad,
because neither of them decides it.

```sql
case
    when typed.quantity <= 0 then 'negative_quantity'
    when products.product_id is null then 'orphan_product_id'
end as rejection_reason
```

**Rejection cascades.** A return whose originating order line was rejected
cannot be attributed to a sale, so it is rejected too, with its own reason. This
is not an injected defect — it is the downstream consequence of one, and without
an explicit rule it would surface later as an unexplained referential failure in
the facts.

**The counts are reconciled, not just counted.** `tests/test_staging.py` asserts
that the rejected models contain exactly the row ids the generator recorded in
`_injection_manifest.json` — the same rows, not merely the same number — and
that clean plus rejected equals the distinct raw count. Nothing vanishes between
the two.

```
negative_quantity  716   orphan_product_id  538   (manifest: 716 / 538)
raw 179,970 -> 179,075 distinct -> 177,821 clean + 1,254 rejected
```

## Alternatives considered

**Filter them out in staging.** One line of SQL, and the volume of bad data
becomes invisible. Nobody can answer "is this getting worse?", and a bug that
starts rejecting 30% of rows looks exactly like a bug that rejects 1%.

**Let them through and fail a test downstream.** Keeps the volume visible but
stops the build on data the pipeline is designed to expect. Bad rows at this rate
are a normal condition, not an incident.

**Repair them.** Clamping a negative quantity to zero or pointing an orphan at
an "unknown product" invents facts. The unknown member exists for references
that genuinely cannot be resolved at fact-build time, which is a different
situation from a source row that was wrong when it arrived.

**A quarantine table outside dbt.** Puts the rule somewhere the lineage graph
cannot see, so `dbt docs` would no longer describe where rows go.

## Consequences

Every hard rule needs a reason code, and the accepted values are tested. Adding
a rule means adding it to the `case` expression and to the `accepted_values`
test, which is deliberate friction: a silent new rejection class is exactly what
this pattern exists to prevent.

The rejected models are queryable, so rejection volume is a metric rather than
an inference:

```sql
select rejection_reason, count(*)
from staging.stg_order_lines_rejected
group by rejection_reason;
```

Rejected rows are excluded from the facts, so the reconciliation test compares
the facts against *clean* staging rather than raw. That is the correct
comparison, and it is why the test is phrased that way.

The cascade means one bad order line can reject several returns. That is the
intended behaviour and the reason returns carry their own reason code —
`orphan_order_line_id` reads as a consequence, not a mystery.

`make dq-breakage` exercises both rules deliberately, so the pattern is
demonstrated working rather than asserted. See the data quality section of
`architecture.md`.
