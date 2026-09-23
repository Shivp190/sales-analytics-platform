{#
    The customer SCD2 timeline, re-dated onto business dates.

    Two corrections turn raw snapshot output into a dimension the facts can join
    to by order date:

    1. The first version starts at signup, not at the first replay step. The
       loader materialises *every* customer at every as-of date, including ones
       who sign up in 2026, so each customer's earliest snapshot row carries the
       date replay happened to begin (2023-01-31) rather than anything about the
       customer. Anchoring version one to signup_date makes coverage exact: every
       order a customer has ever placed falls inside exactly one version, and the
       dimension stays correct even on a build that never replayed.

    2. Ranges are closed against the next version. Snapshots leave dbt_valid_to
       null on the current row; a far-future sentinel means the fact join is a
       plain between, with no `is null` branch to forget.

    A change needs 90 days of tenure in the generator, so a later version's
    valid_from is always past signup and the ranges cannot invert. The singular
    tests in tests/ assert that rather than trusting it.

    Two limits are inherent to replaying at a cadence, not defects:

    * Changes are observed at the step boundary. A move on the 10th becomes a
      version dated the 31st, and orders in between keep the prior version —
      which is what a warehouse snapshotting monthly honestly knows.
    * Customers sign up from 2020 but replay starts when the warehouse window
      opens, so a change dated before the first step is already applied when
      anything is first observed and folds into version one. No orders exist
      before the window, so nothing downstream sees it.

    tests/test_dimensions.py reconciles version counts against the change log
    read exactly this way, so an off-by-one in either limit shows up as a
    mismatch rather than as quietly wrong history.
#}

with versions as (

    select
        customer_id,
        first_name,
        last_name,
        email,
        company_name,
        signup_date,
        segment,
        acquisition_channel,
        territory_id,
        country_code,
        cast(dbt_valid_from as date) as observed_from,
        row_number() over (
            partition by customer_id order by dbt_valid_from
        ) as version_number

    from {{ ref('snap_customers') }}

),

anchored as (

    select
        versions.*,
        case
            when version_number = 1 then signup_date
            else observed_from
        end as valid_from
    from versions

),

ranged as (

    select
        anchored.*,
        coalesce(
            lead(valid_from) over (partition by customer_id order by valid_from),
            cast('{{ var('scd_far_future_date') }}' as date)
        ) as valid_to
    from anchored

)

select
    customer_id,
    version_number,
    first_name,
    last_name,
    email,
    company_name,
    signup_date,
    segment,
    acquisition_channel,
    territory_id,
    country_code,
    valid_from,
    valid_to,
    valid_to = cast('{{ var('scd_far_future_date') }}' as date) as is_current

from ranged
