-- One row per closed-won deal, bucketed by close date. Grain: deal_id.
-- closed_date comes from fct_deals: the deal row's close, or the closed_won
-- stage event when the row's closed_at did not load. A won deal with neither
-- cannot be bucketed and is left out here;
-- tests/assert_closed_deals_have_a_close_date.sql fails the build when one exists.
select
    d.deal_id,
    d.account_id,
    d.source,
    d.industry,
    d.size_tier,
    d.region,
    d.amount,
    d.closed_date,
    d.cycle_days
from {{ ref('fct_deals') }} as d
where d.stage = 'closed_won' and d.closed_date is not null
