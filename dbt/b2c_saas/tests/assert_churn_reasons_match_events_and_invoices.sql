-- app_db.subscriptions.cancel_reason must agree with the two things it
-- summarises: the event stream and billing.
--
-- Returned (each one fails the test):
--   1. a voluntary end with no cancel_request event, or an involuntary end
--      (payment_failed) that has one;
--   2. an involuntary end whose invoice at the instant it ended was paid;
--   3. a voluntary end with an invoice issued at the instant it ended (a
--      subscription that asked to cancel is not billed for the next term);
--   4. an open invoice that is not the uncollected renewal invoice of an
--      involuntary end.
--
-- Checks 2 to 4 run from invoices that exist, so they still hold on a
-- database where a data-quality event has dropped invoice rows. That every
-- involuntary end has its uncollected invoice is checked on the generator's
-- own frames, in tests/b2c_saas/test_billing.py.
with churned as (

    select
        subscription_id,
        renewal_at,
        churn_type,
        cancel_requested_at
    from {{ ref('fct_subscription_renewals') }}
    where is_churned = 1

),

end_invoices as (

    select
        c.subscription_id,
        c.churn_type,
        i.invoice_id,
        i.status
    from churned as c
    left join {{ ref('fct_invoices') }} as i
        on c.subscription_id = i.subscription_id
        and c.renewal_at = i.issued_at

),

request_mismatch as (

    select
        subscription_id,
        'cancel reason and cancel_request event disagree' as problem
    from churned
    where (churn_type = 'voluntary' and cancel_requested_at is null)
        or (churn_type = 'involuntary' and cancel_requested_at is not null)

),

involuntary_invoice as (

    select
        e.subscription_id,
        'involuntary end with a paid invoice at the end' as problem
    from end_invoices as e
    where e.churn_type = 'involuntary'
        and e.status = 'paid'

),

voluntary_invoice as (

    select
        subscription_id,
        'voluntary end billed for the next term' as problem
    from end_invoices
    where churn_type = 'voluntary'
        and invoice_id is not null

),

stray_open as (

    select
        i.subscription_id,
        'open invoice on a subscription that did not end for non-payment there' as problem
    from {{ ref('fct_invoices') }} as i
    left join churned as c
        on i.subscription_id = c.subscription_id
        and i.issued_at = c.renewal_at
        and c.churn_type = 'involuntary'
    where i.status = 'open'
        and c.subscription_id is null
        and i.issued_date <= (select max(renewal_date) from {{ ref('fct_subscription_renewals') }})

)

select * from request_mismatch
union all
select * from involuntary_invoice
union all
select * from voluntary_invoice
union all
select * from stray_open
