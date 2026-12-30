-- One row per renewal that came due. Grain: (subscription_id, term_number).
-- Feeds the renewal-based customer_churn_rate: of the subscriptions up for
-- renewal in a period, the share that had cancelled.
--
-- Definitions (all from app_db.subscription_events and app_db.plans):
--
--   Paid start   The subscription's trial_convert, direct_convert or resurrect
--                event. A subscription has one; a resurrect opens a new
--                subscription_id, so it starts a new first term.
--   Term         A billing period, counted in calendar time from the paid
--                start: one month on a monthly plan, one year on an annual
--                plan. Term k runs from paid start + (k - 1) periods up to
--                paid start + k periods, at the paid start's time of day.
--                A day the month does not have is the month's last day: a
--                Jan 31 start renews Feb 28 (or 29), then Mar 31, and a Feb 29
--                start renews Feb 28 in a common year. Every term is counted
--                from the paid start, so the anchor day never drifts, and
--                nothing moves the anchor: an upgrade or downgrade changes the
--                plan and leaves the renewal date alone. (Plan changes never
--                switch billing period here;
--                tests/assert_plan_changes_keep_billing_period fails if one
--                does.) These are the instants billing.invoices is issued on;
--                tests/assert_renewals_match_invoice_periods checks it.
--   Renewal      The instant a term ends, paid start + k periods. The
--                subscription is up for renewal on that date: it either
--                renews (a new term starts, and billing issues an invoice) or
--                it has cancelled.
--   Churned      The subscription cancelled during the term, so the renewal
--                did not happen. The cancel is attributed to the renewal it
--                prevented, on the renewal date, not to the day of the cancel.
--                An annual subscriber who cancels in month two counts as churn
--                in the month their year would have renewed.
--
-- Only renewals that have come due are kept (renewal_date on or before the
-- last day of the subscription event stream). A cancel whose renewal date is
-- still in the future is not here yet; it appears when that date arrives.
with events as (

    select * from {{ ref('stg_subscription_events') }}

),

paid_starts as (

    select
        subscription_id,
        user_id,
        occurred_at as started_at,
        to_plan_id  as start_plan_id
    from events
    where event_type in ('trial_convert', 'direct_convert', 'resurrect')
    qualify row_number() over (
        partition by subscription_id
        order by occurred_at, event_id
    ) = 1

),

cancels as (

    select
        subscription_id,
        min(occurred_at) as canceled_at
    from events
    where event_type = 'cancel'
    group by 1

),

data_bounds as (

    -- The last day the subscription event stream covers. Not the wider bound
    -- fct_subscription_days uses (payment retries run past it): a renewal
    -- after the last event day could only ever look renewed.
    select max(event_date) as max_date
    from {{ ref('stg_subscription_events') }}

),

subscriptions as (

    select
        s.subscription_id,
        s.user_id,
        s.started_at,
        c.canceled_at,
        p.billing_period,
        case when p.billing_period = 'annual' then 12 else 1 end as term_months,
        -- the paid spell ends at the cancel, or is still running the day after
        -- the last observed date
        coalesce(c.canceled_at, cast(b.max_date + 1 as timestamp)) as spell_end_at
    from paid_starts as s
    cross join data_bounds as b
    left join cancels as c on s.subscription_id = c.subscription_id
    left join {{ ref('dim_plans') }} as p on s.start_plan_id = p.plan_id

),

candidates as (

    -- The last term that can have begun before the spell ended is the one
    -- whose start falls in the spell end's calendar month, or the last one
    -- before that month.
    select
        *,
        cast(floor(datediff('month', started_at, spell_end_at) / term_months) as integer)
            as periods_to_end_month
    from subscriptions

),

counted as (

    -- terms that began before the spell ended; a cancel falls in the last one
    select
        *,
        greatest(
            1,
            periods_to_end_month
            + case
                when started_at + to_months(periods_to_end_month * term_months) < spell_end_at
                    then 1
                else 0
            end
        ) as terms_started
    from candidates

),

terms as (

    select
        c.*,
        unnest(generate_series(1, c.terms_started)) as term_number
    from counted as c

),

renewals as (

    select
        t.subscription_id,
        t.user_id,
        t.term_number,
        t.billing_period,
        t.term_months,
        t.started_at + to_months((t.term_number - 1) * t.term_months) as term_start_at,
        t.started_at + to_months(t.term_number * t.term_months)       as renewal_at,
        t.canceled_at is not null and t.term_number = t.terms_started as is_churned,
        t.canceled_at
    from terms as t

),

plan_events as (

    select
        subscription_id,
        event_id,
        occurred_at,
        to_plan_id
    from events
    where event_type in ('trial_convert', 'direct_convert', 'resurrect', 'upgrade', 'downgrade')

),

renewal_plans as (

    -- the plan in force when the term ended: the last plan-setting event
    -- before the renewal instant (a cancelled subscription has none after
    -- its cancel)
    select
        r.subscription_id,
        r.term_number,
        pe.to_plan_id as plan_id
    from renewals as r
    inner join plan_events as pe
        on r.subscription_id = pe.subscription_id
        and pe.occurred_at < r.renewal_at
    qualify row_number() over (
        partition by r.subscription_id, r.term_number
        order by pe.occurred_at desc, pe.event_id desc
    ) = 1

)

select
    cast(r.subscription_id as varchar) || '-' || cast(r.term_number as varchar) as renewal_id,
    r.subscription_id,
    r.user_id,
    r.term_number,
    r.term_start_at,
    r.renewal_at,
    cast(r.renewal_at as date) as renewal_date,
    rp.plan_id,
    p.plan_name as plan,
    r.billing_period,
    r.term_months,
    case when r.is_churned then r.canceled_at end as canceled_at,
    case when r.is_churned then 1 else 0 end as is_churned,
    case when r.is_churned then 0 else 1 end as is_renewed
from renewals as r
cross join data_bounds as b
left join renewal_plans as rp
    on r.subscription_id = rp.subscription_id
    and r.term_number = rp.term_number
left join {{ ref('dim_plans') }} as p on rp.plan_id = p.plan_id
where cast(r.renewal_at as date) <= b.max_date
