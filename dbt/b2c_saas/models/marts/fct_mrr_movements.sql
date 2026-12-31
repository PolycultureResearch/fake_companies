-- One row per MRR-moving subscription event. Grain: event_id.
-- Movement amount uses monthly-equivalent price (annual = price/12), so
-- movements telescope to active MRR. Category buckets:
--   trial_convert -> new, resurrect -> new (reactivation), direct_convert -> new,
--   upgrade -> expansion, downgrade -> contraction, cancel -> churned.
--
-- A cancel event is the day the subscription ended: the renewal date after
-- the subscriber's cancel request, or the renewal date whose invoice was never
-- collected. churn_type says which (voluntary or involuntary), from
-- app_db.subscriptions.cancel_reason; it is null on every other event. A
-- cancel_request event moves no MRR and is not here (fct_cancellation_requests
-- has those).
with events as (

    select *
    from {{ ref('stg_subscription_events') }}
    where event_type in ('trial_convert', 'resurrect', 'direct_convert', 'upgrade', 'downgrade', 'cancel')

),

priced as (

    select
        e.event_id,
        e.subscription_id,
        e.user_id,
        e.event_type,
        e.event_date,
        e.occurred_at,
        e.from_plan_id,
        e.to_plan_id,
        coalesce(pt.monthly_price, 0.0) as to_monthly_price,
        coalesce(pf.monthly_price, 0.0) as from_monthly_price,
        coalesce(pt.plan_name, pf.plan_name) as plan,
        case
            when e.event_type != 'cancel' then null
            when s.cancel_reason = 'payment_failed' then 'involuntary'
            else 'voluntary'
        end as churn_type
    from events as e
    left join {{ ref('stg_subscriptions') }} as s on e.subscription_id = s.subscription_id
    left join {{ ref('dim_plans') }} as pt on e.to_plan_id = pt.plan_id
    left join {{ ref('dim_plans') }} as pf on e.from_plan_id = pf.plan_id

),

categorized as (

    select
        *,
        to_monthly_price - from_monthly_price as movement_amount,
        case
            when event_type in ('trial_convert', 'resurrect', 'direct_convert') then 'new'
            when event_type = 'upgrade'                       then 'expansion'
            when event_type = 'downgrade'                     then 'contraction'
            when event_type = 'cancel'                        then 'churned'
        end as category
    from priced

)

select
    event_id,
    subscription_id,
    user_id,
    event_type,
    event_date,
    occurred_at,
    from_plan_id,
    to_plan_id,
    plan,
    category,
    churn_type,
    movement_amount,
    case when category = 'new'         then movement_amount     else 0.0 end as new_mrr_amount,
    case when category = 'expansion'   then movement_amount     else 0.0 end as expansion_mrr_amount,
    case when category = 'contraction' then -movement_amount    else 0.0 end as contraction_mrr_amount,
    case when category = 'churned'     then -movement_amount    else 0.0 end as churned_mrr_amount,
    case when category = 'new'         then 1 else 0 end as is_new_subscription,
    case when event_type = 'resurrect'     then 1 else 0 end as is_reactivation,
    case when event_type = 'direct_convert' then 1 else 0 end as is_direct_conversion,
    case when event_type = 'cancel'        then 1 else 0 end as is_churned_subscription,
    case when churn_type = 'voluntary'     then 1 else 0 end as is_voluntary_churn,
    case when churn_type = 'involuntary'   then 1 else 0 end as is_involuntary_churn
from categorized
