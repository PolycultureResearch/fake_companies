-- fct_subscription_renewals is built from the event stream. Here the same
-- two daily counts (renewals due, and renewals lost to a cancel) are
-- recomputed a different way, from the app_db.subscriptions row: its
-- started_at, canceled_at and plan. Any renewal date where the two disagree is
-- returned.
--
-- From the row: a paid subscription that lasted d days of term length P began
-- ceil(d / P) terms. Each ends in a renewal on started_at + k * P, and the
-- last one is churned when the subscription has cancelled.
with subs as (

    select *
    from {{ source('app_db', 'subscriptions') }}
    qualify row_number() over (partition by subscription_id order by _loaded_at desc) = 1

),

plans as (

    select
        plan_id,
        case when billing_period = 'annual' then 365 else 30 end as term_days
    from {{ source('app_db', 'plans') }}
    qualify row_number() over (partition by plan_id order by _loaded_at desc) = 1

),

last_day as (

    select max(renewal_date) as last_renewal_date
    from {{ ref('fct_subscription_renewals') }}

),

paid as (

    select
        s.subscription_id,
        s.started_at,
        s.canceled_at,
        p.term_days
    from subs as s
    inner join plans as p on s.plan_id = p.plan_id
    where s.started_at is not null

),

raw_renewals as (

    select
        cast(x.started_at + k.k * x.term_days * interval 1 day as date) as renewal_date,
        case
            when x.canceled_at is not null
                and x.canceled_at <= x.started_at + k.k * x.term_days * interval 1 day
            then 1 else 0
        end as is_churned
    from paid as x
    cross join generate_series(1, 1000) as k (k)
    where
        -- term k began before the subscription ended
        (
            x.canceled_at is null
            or x.started_at + (k.k - 1) * x.term_days * interval 1 day < x.canceled_at
            or k.k = 1
        )
        and cast(x.started_at + k.k * x.term_days * interval 1 day as date)
            <= (select last_renewal_date from last_day)

),

raw_agg as (

    select
        renewal_date,
        count(*)        as renewals_due,
        sum(is_churned) as renewals_churned
    from raw_renewals
    group by 1

),

mart_agg as (

    select
        renewal_date,
        count(*)        as renewals_due,
        sum(is_churned) as renewals_churned
    from {{ ref('fct_subscription_renewals') }}
    group by 1

)

select
    coalesce(m.renewal_date, r.renewal_date) as renewal_date,
    m.renewals_due       as mart_renewals_due,
    r.renewals_due       as raw_renewals_due,
    m.renewals_churned   as mart_renewals_churned,
    r.renewals_churned   as raw_renewals_churned
from mart_agg as m
full outer join raw_agg as r on m.renewal_date = r.renewal_date
where coalesce(m.renewals_due, 0) != coalesce(r.renewals_due, 0)
   or coalesce(m.renewals_churned, 0) != coalesce(r.renewals_churned, 0)
