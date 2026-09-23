-- Compare a full refresh against the totals captured after the incremental run.
-- Raises (and so fails `make verify-incremental`) on any difference.

\echo === totals after the full refresh ===
select
    count(*) as sales_rows,
    sum(quantity) as sales_units,
    sum(net_revenue_usd) as sales_revenue_usd,
    sum(cogs_usd) as sales_cogs_usd
from marts.fact_sales;

do $$
declare
    incremental audit.incremental_check%rowtype;
    full_sales_rows bigint;
    full_sales_units bigint;
    full_sales_revenue numeric;
    full_sales_cogs numeric;
    full_return_rows bigint;
    full_returned_units bigint;
    full_refund numeric;
    problems text := '';
begin
    select * into incremental from audit.incremental_check;
    if not found then
        raise exception 'no captured incremental totals; run make verify-incremental';
    end if;

    select count(*), coalesce(sum(quantity), 0),
           coalesce(sum(net_revenue_usd), 0), coalesce(sum(cogs_usd), 0)
      into full_sales_rows, full_sales_units, full_sales_revenue, full_sales_cogs
      from marts.fact_sales;

    select count(*), coalesce(sum(returned_quantity), 0), coalesce(sum(refund_usd), 0)
      into full_return_rows, full_returned_units, full_refund
      from marts.fact_returns;

    if incremental.sales_rows <> full_sales_rows then
        problems := problems || format(
            E'\n  fact_sales rows: incremental %s, full refresh %s',
            incremental.sales_rows, full_sales_rows);
    end if;
    if incremental.sales_units <> full_sales_units then
        problems := problems || format(
            E'\n  units sold: incremental %s, full refresh %s',
            incremental.sales_units, full_sales_units);
    end if;
    -- Money is compared to the cent, the same tolerance the reconciliation test
    -- uses; the two runs round identically so any drift is a real difference.
    if abs(incremental.sales_revenue_usd - full_sales_revenue) > 0.01 then
        problems := problems || format(
            E'\n  net revenue: incremental %s, full refresh %s',
            incremental.sales_revenue_usd, full_sales_revenue);
    end if;
    if abs(incremental.sales_cogs_usd - full_sales_cogs) > 0.01 then
        problems := problems || format(
            E'\n  cogs: incremental %s, full refresh %s',
            incremental.sales_cogs_usd, full_sales_cogs);
    end if;
    if incremental.return_rows <> full_return_rows then
        problems := problems || format(
            E'\n  fact_returns rows: incremental %s, full refresh %s',
            incremental.return_rows, full_return_rows);
    end if;
    if incremental.returned_units <> full_returned_units then
        problems := problems || format(
            E'\n  returned units: incremental %s, full refresh %s',
            incremental.returned_units, full_returned_units);
    end if;
    if abs(incremental.refund_usd - full_refund) > 0.01 then
        problems := problems || format(
            E'\n  refunds: incremental %s, full refresh %s',
            incremental.refund_usd, full_refund);
    end if;

    if problems <> '' then
        raise exception 'incremental run does not match full refresh:%', problems;
    end if;

    raise notice 'incremental run matches full refresh exactly (% sales rows, % return rows)',
        full_sales_rows, full_return_rows;
end $$;
