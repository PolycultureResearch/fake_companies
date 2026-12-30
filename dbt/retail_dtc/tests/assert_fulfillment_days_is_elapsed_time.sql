-- fulfillment_days is elapsed time (delivered_at minus placed_at, in days with
-- fractions), recomputed here from the raw tables. A row is returned, and the
-- test fails, when a delivered order's fulfillment_days differs from that, is
-- negative, or is missing; or when an undelivered order has a value.
with raw_orders as (

    select order_id, placed_at
    from {{ source('shop_db', 'orders') }}
    qualify row_number() over (partition by order_id order by _loaded_at desc) = 1

),

raw_shipments as (

    select order_id, delivered_at
    from {{ source('fulfillment', 'shipments') }}
    qualify row_number() over (partition by shipment_id order by _loaded_at desc) = 1

),

expected as (

    select
        o.order_id,
        cast(date_diff('microsecond', o.placed_at, s.delivered_at) as double)
            / 86400000000.0 as elapsed_days
    from raw_orders as o
    left join raw_shipments as s on o.order_id = s.order_id

)

select
    f.order_id,
    f.fulfillment_days,
    e.elapsed_days
from {{ ref('fct_orders') }} as f
inner join expected as e on f.order_id = e.order_id
where (e.elapsed_days is null) != (f.fulfillment_days is null)
   or abs(f.fulfillment_days - e.elapsed_days) > 1e-9
   or f.fulfillment_days < 0
