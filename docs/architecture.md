# Architecture

> Stub — filled in progressively; the full diagram and narrative land in Phase 11.

## Layers

| Layer | Schema | Built by | Phase |
|---|---|---|---|
| Source | — | synthetic generator + Frankfurter FX API | 2 |
| Raw | `raw` | Python loaders (text-typed, as-is, with load metadata) | 3 |
| Staging | `staging` | dbt views: cast, trim, dedupe, rename, reject bad rows | 4 |
| Intermediate | `intermediate` | dbt: reusable business logic | 5–6 |
| Marts | `marts` | dbt: `dim_*` (SCD2 snapshots) and `fact_*` (incremental) | 5–6 |
| KPI | `kpi` | dbt: monthly KPI models + executive summary | 7 |
| Audit | `audit` | load log and data-quality results | 3, 8 |
| BI | — | Power BI connecting as `bi_reader` | 10 |

## Principles

- Raw is immutable and reloadable; all cleaning happens in dbt.
- Rows failing hard rules go to `stg_*_rejected`, never silently dropped.
- Dimension history is preserved (SCD Type 2); facts join the dimension version
  valid at transaction time.
- Every model is documented and tested in YAML alongside its SQL.
