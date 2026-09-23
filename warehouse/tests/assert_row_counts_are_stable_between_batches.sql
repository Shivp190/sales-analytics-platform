{#
    A batch that loads dramatically more or fewer rows than the one before it is
    the earliest signal that something upstream broke -- a truncated export, a
    partial file, a source that silently started filtering.

    Warn, not error. A legitimate reload at a different scale trips this, and so
    does the first delta batch after a full load, so failing the build would
    train everyone to ignore it. It belongs in audit.dq_results as something to
    look at, which is exactly what a warn is for.

    Compares the two most recent *successful* batches per table. Failed loads
    are excluded: comparing against a batch that died halfway would report an
    anomaly caused by the failure already recorded in load_log.

    Delta files are excluded too. They load a deliberate fraction of a table
    under their own source_file, so measuring them against a full load would
    always look like a collapse.
#}

{{ config(severity='warn') }}

{% set change_threshold = 0.25 %}

with successful_loads as (

    select
        table_name,
        batch_id,
        source_file,
        row_count,
        started_at,
        row_number() over (
            partition by table_name, source_file order by started_at desc
        ) as recency
    from {{ source('audit', 'load_log') }}
    where status = 'success'
        and row_count is not null
        and source_file not like '%\_late.csv'

),

latest as (

    select *
    from successful_loads
    where recency = 1

),

previous as (

    select *
    from successful_loads
    where recency = 2

),

compared as (

    select
        latest.table_name,
        latest.source_file,
        previous.row_count as previous_row_count,
        latest.row_count as latest_row_count,
        latest.batch_id as latest_batch_id,
        previous.batch_id as previous_batch_id,
        abs(latest.row_count - previous.row_count)
        / nullif(cast(previous.row_count as numeric), 0) as change_ratio
    from latest
    inner join previous
        on latest.table_name = previous.table_name
            and latest.source_file = previous.source_file

)

select *
from compared
where change_ratio > {{ change_threshold }}
