-- One row per cancel request. Grain: subscription_id (a subscription has at
-- most one: after the request it cannot change plan or ask again, and a
-- resurrect opens a new subscription_id).
--
-- A cancel request turns off auto-renew on the day it is made. The
-- subscription stays active and paid until its next renewal date and ends
-- there (the cancel event). So requests are dated earlier than the churn they
-- cause: up to a month earlier on a monthly plan, up to a year on an annual
-- plan. Count requests here by request_date; count churn by the day the
-- subscription ended (fct_mrr_movements) or by the renewal it did not make
-- (fct_subscription_renewals).
--
-- scheduled_end_at is the renewal instant the subscription ends on. It is in
-- the future for a request whose term has not run out by the end of the data;
-- that subscription is still active and has_ended is 0.
--
-- A subscription that ended for non-payment has no request and is not here.
with requests as (

    select *
    from {{ ref('stg_subscription_events') }}
    where event_type = 'cancel_request'
    qualify row_number() over (
        partition by subscription_id
        order by occurred_at, event_id
    ) = 1

),

paid_starts as (

    select
        subscription_id,
        occurred_at as started_at
    from {{ ref('stg_subscription_events') }}
    where event_type in ('trial_convert', 'direct_convert', 'resurrect')
    qualify row_number() over (
        partition by subscription_id
        order by occurred_at, event_id
    ) = 1

),

ends as (

    select
        subscription_id,
        min(occurred_at) as canceled_at
    from {{ ref('stg_subscription_events') }}
    where event_type = 'cancel'
    group by 1

),

termed as (

    select
        r.event_id,
        r.subscription_id,
        r.user_id,
        r.occurred_at as requested_at,
        r.event_date  as request_date,
        r.to_plan_id  as plan_id,
        p.plan_name   as plan,
        p.billing_period,
        s.started_at,
        e.canceled_at,
        case when p.billing_period = 'annual' then 12 else 1 end as term_months,
        cast(
            floor(
                datediff('month', s.started_at, r.occurred_at)
                / (case when p.billing_period = 'annual' then 12 else 1 end)
            ) as integer
        ) as periods_to_request_month
    from requests as r
    inner join paid_starts as s on r.subscription_id = s.subscription_id
    left join ends as e on r.subscription_id = e.subscription_id
    left join {{ ref('dim_plans') }} as p on r.to_plan_id = p.plan_id

),

scheduled as (

    -- the first renewal instant after the request: the last one in the
    -- request's calendar month or before it if that is still ahead, else the
    -- one after
    select
        *,
        case
            when started_at + to_months(periods_to_request_month * term_months) > requested_at
                then started_at + to_months(periods_to_request_month * term_months)
            else started_at + to_months((periods_to_request_month + 1) * term_months)
        end as scheduled_end_at
    from termed

)

select
    subscription_id,
    event_id,
    user_id,
    requested_at,
    request_date,
    plan_id,
    plan,
    billing_period,
    scheduled_end_at,
    canceled_at,
    case when canceled_at is not null then 1 else 0 end as has_ended,
    datediff('day', cast(requested_at as date), cast(scheduled_end_at as date))
        as days_before_renewal
from scheduled
