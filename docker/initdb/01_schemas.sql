-- Creates the warehouse schemas. Runs once, on first initialisation of an
-- empty data volume, as POSTGRES_USER (the owner used by ingestion and dbt).

set client_min_messages = warning;

create schema if not exists raw;
create schema if not exists staging;
create schema if not exists snapshots;
create schema if not exists intermediate;
create schema if not exists marts;
create schema if not exists kpi;
create schema if not exists audit;

comment on schema raw is
    'Landing zone. Text-typed, as-loaded source data plus _loaded_at / _source_file / _batch_id / _source_row_number.';
comment on schema staging is
    'dbt staging views: typed, trimmed, deduplicated, renamed. Rejected rows land in stg_*_rejected.';
comment on schema snapshots is
    'dbt snapshot tables: SCD Type 2 history of the raw feeds, built by replaying the loader timeline. Source for dim_* versions.';
comment on schema intermediate is
    'dbt intermediate models: reusable business logic between staging and marts.';
comment on schema marts is
    'Dimensional layer: dim_* (SCD Type 2) and fact_* (incremental) models.';
comment on schema kpi is
    'Presentation layer: monthly KPI models and kpi_executive_summary, consumed by Power BI.';
comment on schema audit is
    'Operational metadata: load_log (ingestion batches) and dq_results (data quality outcomes).';

-- Nobody should be creating objects in public on an analytics database.
revoke create on schema public from public;
