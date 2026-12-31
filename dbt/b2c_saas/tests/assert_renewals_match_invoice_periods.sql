-- billing.invoices and fct_subscription_renewals are built separately: the
-- generator issues an invoice at the start of every billing period, and the
-- mart derives renewal instants from app_db.subscription_events. Both count
-- periods in calendar time from the paid start (one month or one year, a
-- missing day of the month becoming the month's last day), so they must land
-- on the same instants.
--
-- Returned: any invoice, issued on or before the last renewal date in the
-- mart, that is none of:
--   - the subscription's first invoice (issued at its paid start);
--   - issued at the exact instant of a renewal the mart marks as renewed;
--   - issued at the exact instant of a renewal the mart marks as churned for
--     non-payment (churn_type involuntary), and not paid. That is the invoice
--     billing tried and failed to collect: the subscription ended on its issue
--     date. A voluntary end is not billed for the next term, so an invoice at
--     a voluntarily churned renewal is still returned.
--
-- The check runs from invoices to renewals only, so it still holds on a
-- database where a data-quality event has dropped invoice rows.
with invoices as (

    select
        invoice_id,
        subscription_id,
        issued_at,
        issued_date,
        status
    from {{ ref('fct_invoices') }}

),

paid_starts as (

    select
        subscription_id,
        min(term_start_at) as started_at
    from {{ ref('fct_subscription_renewals') }}
    where term_number = 1
    group by 1

),

renewed as (

    select
        subscription_id,
        renewal_at
    from {{ ref('fct_subscription_renewals') }}
    where is_renewed = 1

),

uncollected as (

    select
        subscription_id,
        renewal_at
    from {{ ref('fct_subscription_renewals') }}
    where churn_type = 'involuntary'

),

last_day as (

    select max(renewal_date) as last_renewal_date
    from {{ ref('fct_subscription_renewals') }}

)

select
    i.invoice_id,
    i.subscription_id,
    i.issued_at
from invoices as i
inner join paid_starts as s on i.subscription_id = s.subscription_id
left join renewed as r
    on i.subscription_id = r.subscription_id
    and i.issued_at = r.renewal_at
left join uncollected as u
    on i.subscription_id = u.subscription_id
    and i.issued_at = u.renewal_at
    and i.status != 'paid'
where i.issued_date <= (select last_renewal_date from last_day)
    and i.issued_at != s.started_at
    and r.subscription_id is null
    and u.subscription_id is null
