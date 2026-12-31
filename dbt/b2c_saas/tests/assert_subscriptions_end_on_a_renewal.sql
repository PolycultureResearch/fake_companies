-- Cancel at period end: a paid subscription only ends on a renewal date.
--
-- Returned (each one fails the test):
--   1. a churned renewal whose cancel event is not at the renewal instant;
--   2. a cancel request whose subscription ended at any instant other than
--      the first renewal after the request;
--   3. a cancel request made at or after the end of its subscription;
--   4. a paid subscription with a cancel event that fct_subscription_renewals
--      does not show as churned at a renewal that has come due.
with churned as (

    select
        subscription_id,
        renewal_at,
        canceled_at
    from {{ ref('fct_subscription_renewals') }}
    where is_churned = 1

),

off_renewal as (

    select
        subscription_id,
        'cancel event is not at the renewal instant' as problem
    from churned
    where canceled_at != renewal_at

),

wrong_end as (

    select
        subscription_id,
        'ended at an instant other than the first renewal after the request' as problem
    from {{ ref('fct_cancellation_requests') }}
    where canceled_at is not null
        and canceled_at != scheduled_end_at

),

late_request as (

    select
        subscription_id,
        'cancel request at or after the end' as problem
    from {{ ref('fct_cancellation_requests') }}
    where canceled_at is not null
        and requested_at >= canceled_at

),

paid_cancels as (

    select distinct subscription_id
    from {{ ref('fct_mrr_movements') }}
    where event_type = 'cancel'

),

unmatched as (

    select
        p.subscription_id,
        'cancel event with no churned renewal' as problem
    from paid_cancels as p
    left join churned as c on p.subscription_id = c.subscription_id
    where c.subscription_id is null

)

select * from off_renewal
union all
select * from wrong_end
union all
select * from late_request
union all
select * from unmatched
