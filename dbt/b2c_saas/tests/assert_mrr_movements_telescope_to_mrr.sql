-- MRR is the running total of its movements: on every day, the MRR level in
-- fct_subscription_days must equal the sum of fct_mrr_movements.movement_amount
-- for every event on or before that day. Equivalently, net new MRR over any
-- window equals the change in MRR across it.
--
-- The two marts are built separately from the event stream, so this fails when
-- one of them handles an event type the other does not (a paid start that only
-- one side counts, for example). Any day where they differ is returned.
with daily_mrr as (

    select
        date_day,
        sum(mrr_amount) as mrr
    from {{ ref('fct_subscription_days') }}
    group by 1

),

daily_movement as (

    select
        event_date,
        sum(movement_amount) as net_new_mrr
    from {{ ref('fct_mrr_movements') }}
    group by 1

),

bounds as (

    select
        min(event_date) as first_day,
        max(event_date) as last_day
    from {{ ref('stg_subscription_events') }}

),

days as (

    select ts.date_day
    from {{ ref('metricflow_time_spine') }} as ts
    cross join bounds as b
    where ts.date_day between b.first_day and b.last_day

),

running as (

    select
        d.date_day,
        sum(coalesce(m.net_new_mrr, 0.0)) over (
            order by d.date_day
            rows between unbounded preceding and current row
        ) as cumulative_net_new_mrr
    from days as d
    left join daily_movement as m on d.date_day = m.event_date

)

select
    r.date_day,
    coalesce(s.mrr, 0.0)        as mrr,
    r.cumulative_net_new_mrr
from running as r
left join daily_mrr as s on r.date_day = s.date_day
where abs(coalesce(s.mrr, 0.0) - r.cumulative_net_new_mrr) > 0.01
