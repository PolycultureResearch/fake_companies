-- Daily open-pipeline grid: one row per (deal, day the deal was open).
-- Powers open_deals / open_pipeline_value / open_deal_age_days as true daily
-- snapshots; age_days is how long the deal had been open that day. A deal is
-- open from its creation day until the day before it closes (or through the
-- observed timeline end for still-open deals). The close date is fct_deals',
-- which falls back to the closing stage event when the deal row's closed_at
-- did not load, so such a deal leaves the pipeline on the day it closed.
--
-- opening_day is the next day: a deal open at the end of date_day is open at
-- the start of opening_day. Bucketed by it, the grid counts the deals open as
-- each day begins, the denominator of the pipeline's exit rate (closes over
-- the deals that were open to close).
with bounds as (

    select max(created_date) as last_day from {{ ref('fct_deals') }}

),

deals as (

    select
        deal_id,
        account_id,
        source,
        industry,
        size_tier,
        amount,
        created_date,
        coalesce(closed_date, (select last_day from bounds) + 1) as end_date
    from {{ ref('fct_deals') }}

)

select
    d.deal_id,
    d.account_id,
    d.source,
    d.industry,
    d.size_tier,
    d.amount,
    t.date_day,
    cast(t.date_day + interval 1 day as date) as opening_day,
    date_diff('day', d.created_date, t.date_day) as age_days
from deals as d
inner join {{ ref('metricflow_time_spine') }} as t
    on t.date_day >= d.created_date
    and t.date_day < d.end_date
    and t.date_day <= (select last_day from bounds)
