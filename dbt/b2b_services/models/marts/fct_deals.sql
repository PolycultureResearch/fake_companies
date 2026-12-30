-- One row per deal. Grain: deal_id.
--
-- closed_at is the deal row's own close timestamp when it has one. When the
-- row's is null (a field that failed to load) and the deal's stage events hold
-- a closed_won or closed_lost event, the close is taken from that event, so a
-- closed deal is never left without a close date. closed_at_source says which
-- one was used: 'deal_row', 'stage_event', or null for a deal with no close.
-- tests/assert_closed_deals_have_a_close_date.sql fails if a deal in a closed
-- stage still has no close date after this (neither source has it).
with stage_closes as (

    select
        deal_id,
        min(occurred_at) as closed_at
    from {{ ref('stg_stage_events') }}
    where stage in ('closed_won', 'closed_lost')
    group by 1

),

deals as (

    select
        d.*,
        coalesce(d.closed_at, c.closed_at) as resolved_closed_at,
        case
            when d.closed_at is not null then 'deal_row'
            when c.closed_at is not null then 'stage_event'
        end as closed_at_source
    from {{ ref('stg_deals') }} as d
    left join stage_closes as c
        on d.deal_id = c.deal_id

)

select
    d.deal_id,
    d.account_id,
    d.contact_id,
    d.source,
    d.industry,
    d.size_tier,
    d.region,
    d.stage,
    d.amount,
    d.created_at,
    d.created_date,
    d.resolved_closed_at as closed_at,
    cast(d.resolved_closed_at as date) as closed_date,
    d.closed_at_source,
    date_diff('day', d.created_at, d.resolved_closed_at) as cycle_days
from deals as d
