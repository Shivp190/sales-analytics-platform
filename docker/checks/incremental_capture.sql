-- Capture fact totals after an incremental run, so they can be compared with a
-- full refresh of the same data. Run via `make verify-incremental`.

set client_min_messages = warning;

create schema if not exists audit;
drop table if exists audit.incremental_check;

create table audit.incremental_check as
select
    (select count(*) from marts.fact_sales) as sales_rows,
    (select coalesce(sum(quantity), 0) from marts.fact_sales) as sales_units,
    (select coalesce(sum(net_revenue_usd), 0) from marts.fact_sales) as sales_revenue_usd,
    (select coalesce(sum(cogs_usd), 0) from marts.fact_sales) as sales_cogs_usd,
    (select count(*) from marts.fact_returns) as return_rows,
    (select coalesce(sum(returned_quantity), 0) from marts.fact_returns) as returned_units,
    (select coalesce(sum(refund_usd), 0) from marts.fact_returns) as refund_usd;

comment on table audit.incremental_check is
    'Fact totals captured after an incremental run, compared against a full refresh by make verify-incremental.';

\echo === totals after the incremental run ===
select * from audit.incremental_check;
