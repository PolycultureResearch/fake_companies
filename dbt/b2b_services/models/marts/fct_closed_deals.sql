-- One row per closed deal, won or lost, bucketed by close date. Grain: deal_id.
-- The outcome and the close date come from fct_deals: the deal row's own
-- stage and close, or the closing stage event when the row's closed_at did
-- not load. Deals lost, closed deals and the win-rate denominator read this
-- model, so they agree with fct_won_deals when stage events are missing.
-- A closed deal with no close date from either source cannot be bucketed and
-- is left out here; tests/assert_closed_deals_have_a_close_date.sql fails the
-- build when one exists.
select
    d.deal_id,
    d.account_id,
    d.source,
    d.industry,
    d.size_tier,
    d.region,
    d.stage as outcome,
    d.amount,
    d.closed_date,
    d.cycle_days
from {{ ref('fct_deals') }} as d
where d.stage in ('closed_won', 'closed_lost') and d.closed_date is not null
