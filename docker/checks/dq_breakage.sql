-- Deliberately corrupt the raw layer, four ways, so the data-quality suite can
-- be seen catching each one. Run via `make dq-breakage`, which restores the
-- data afterwards by reloading from the CSVs.
--
-- Each corruption targets a different class of check, because a demonstration
-- that only trips one kind of test proves only that one kind works:
--
--   1. referential  -- an order line pointing at a product that does not exist
--   2. domain       -- a negative quantity, which staging must reject
--   3. uniqueness   -- a duplicated natural key
--   4. distribution -- a day of revenue inflated far beyond any real day
--
-- Raw is text-typed and reloadable, so writing nonsense into it is safe: the
-- CSVs on disk remain the source of truth.

set client_min_messages = warning;

\echo
\echo === breaking the data on purpose ===

-- 1. Referential: point 50 order lines at a product id that was never in the
--    catalogue. Staging must route these to stg_order_lines_rejected.
update raw.order_lines
set product_id = 'P-DOES-NOT-EXIST'
where order_line_id in (
    select order_line_id from raw.order_lines order by order_line_id limit 50
);
\echo '  1. 50 order lines now reference a non-existent product'

-- 2. Domain: negative quantities, which the hard rules reject.
update raw.order_lines
set quantity = '-5'
where order_line_id in (
    select order_line_id from raw.order_lines order by order_line_id offset 100 limit 30
);
\echo '  2. 30 order lines now carry a negative quantity'

-- 3. Uniqueness: duplicate a return id. Returns are deduplicated nowhere, so
--    the unique test on stg_returns.return_id is what has to catch this.
insert into raw.returns
select * from raw.returns order by return_id limit 25;
\echo '  3. 25 returns duplicated'

-- 4. Distribution: inflate one day's line amounts a hundredfold. Every money
--    column is scaled together, so gross still equals net plus discount and
--    every key still resolves -- the row is structurally perfect and merely
--    absurd. Only the distribution check can see this one, which is the whole
--    reason distribution checks exist alongside structural ones.
update raw.order_lines
set unit_price_local = cast(cast(unit_price_local as numeric) * 100 as text),
    gross_amount_local = cast(cast(gross_amount_local as numeric) * 100 as text),
    discount_amount_local = cast(cast(discount_amount_local as numeric) * 100 as text),
    net_amount_local = cast(cast(net_amount_local as numeric) * 100 as text)
where order_id in (
    select order_id from raw.orders where trim(order_date) = '2025-06-16'
);
\echo '  4. 2025-06-16 line amounts inflated 100x'

-- Every corruption above is an in-place UPDATE, which leaves _loaded_at alone.
-- The facts are incremental on that timestamp, so without this they would never
-- see any of it and the demonstration would quietly prove nothing. A real
-- corrupt re-delivery arrives with a fresh load timestamp, so stamp one.
update raw.order_lines set _loaded_at = now()
where product_id = 'P-DOES-NOT-EXIST'
    or quantity = '-5'
    or order_id in (select order_id from raw.orders where trim(order_date) = '2025-06-16');
\echo '     (load timestamps advanced, as a real re-delivery would)'
\echo
