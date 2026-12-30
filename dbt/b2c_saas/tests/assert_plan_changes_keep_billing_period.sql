-- fct_subscription_renewals measures every term of a subscription with the
-- billing period of the plan it started on (one calendar month on a monthly plan, one year on an annual plan).
-- That holds only while an upgrade or downgrade stays within one billing
-- period. A plan change that switches between monthly and annual is returned
-- here and fails the test: the renewal dates after it would need a rule this
-- project does not have yet.
select
    e.event_id,
    e.subscription_id,
    e.event_type,
    pf.billing_period as from_billing_period,
    pt.billing_period as to_billing_period
from {{ ref('stg_subscription_events') }} as e
inner join {{ ref('dim_plans') }} as pf on e.from_plan_id = pf.plan_id
inner join {{ ref('dim_plans') }} as pt on e.to_plan_id = pt.plan_id
where e.event_type in ('upgrade', 'downgrade')
  and pf.billing_period != pt.billing_period
