-- A deal in a closed stage must have a close date. fct_deals takes it from the
-- deal row, or from the deal's closed_won / closed_lost stage event when the
-- row's closed_at is null. A deal returned here has neither: it would be
-- missing from bookings and deals_won, and would count as open pipeline
-- forever. The test fails so that this is seen, not absorbed.
select
    deal_id,
    stage,
    amount,
    created_at
from {{ ref('fct_deals') }}
where stage in ('closed_won', 'closed_lost')
  and closed_date is null
