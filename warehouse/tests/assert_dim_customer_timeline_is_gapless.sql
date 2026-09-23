{#
    A customer's versions tile their timeline without gaps, starting at signup.

    A gap would strand any order placed inside it on no version at all, so it
    would drop out of the facts entirely rather than fail loudly. Checks both
    ends: version one begins on signup_date, and every later version begins
    exactly where its predecessor ended.
#}

with versions as (

    select
        customer_id,
        version_number,
        signup_date,
        valid_from,
        valid_to,
        lag(valid_to) over (
            partition by customer_id order by valid_from
        ) as previous_valid_to
    from {{ ref('dim_customer') }}
    where not is_unknown_member

)

select
    customer_id,
    version_number,
    signup_date,
    valid_from,
    previous_valid_to
from versions
where
    (version_number = 1 and valid_from <> signup_date)
    or (version_number > 1 and valid_from <> previous_valid_to)
