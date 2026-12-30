-- One row per order, enriched with fulfillment timing. Grain: order_id.
--
-- fulfillment_days is elapsed time: delivered_at minus placed_at, in days with
-- fractions (36 hours is 1.5). It does not count calendar days: an order placed
-- at 23:00 and delivered at 01:00 two days later took 1.08 days, not 2.
-- Null until the order is delivered.
select
    o.order_id,
    o.customer_id,
    o.session_id,
    o.order_date,
    o.placed_at,
    o.channel,
    o.country,
    o.device,
    o.is_first_order,
    o.discount_code,
    o.item_count,
    o.gross_amount,
    o.discount_amount,
    o.shipping_amount,
    o.total_amount,
    s.carrier,
    s.status as fulfillment_status,
    s.shipped_at,
    s.delivered_at,
    epoch(s.delivered_at - o.placed_at) / 86400.0 as fulfillment_days
from {{ ref('stg_orders') }} as o
left join {{ ref('stg_shipments') }} as s
    on o.order_id = s.order_id
