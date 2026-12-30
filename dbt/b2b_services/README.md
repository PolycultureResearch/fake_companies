# fake_companies_b2b (b2b_services dbt project)

Models the B2B services raw tables (Meridian Partners and friends):
staging views -> marts -> MetricFlow semantic layer. Same consumer contract
as every vertical: daily series via
`mf query --metrics <m> --group-by metric_time__day --csv`.

    FAKE_DB=../../out/meridian.duckdb dbt build
    mf validate-configs

## Close dates

A deal's close date is `crm.deals.closed_at`. When that field is null on a
deal that has a `closed_won` or `closed_lost` event in `crm.deal_stage_events`,
`fct_deals` takes the close timestamp from the event (`closed_at_source` =
`stage_event`). Won deals, bookings, the sales cycle and the open-pipeline grid
all read the close date from `fct_deals`, so a close date that failed to load
does not drop a won deal or leave a closed deal in the open pipeline.
`tests/assert_closed_deals_have_a_close_date.sql` fails the build if a deal in
a closed stage has a close date in neither place.

## Won deals by the deal's dimensions

The `won_deals` semantic model carries a foreign entity `deal` (its `deal_id`)
next to its primary entity `won_deal`, so MetricFlow joins it to the `deals`
model. Every metric built on it (`deals_won`, `bookings`, `avg_deal_size`,
`sales_cycle_days`) can be grouped by any dimension of the deal:
`deal__source`, `deal__industry`, `deal__size_tier`, `deal__region`,
`deal__stage` and `deal__created_date`.

    mf query --metrics deals_won,bookings --group-by deal__source

`win_rate` (`deals_won / closed_deals`) can be grouped the same way, because
`stage_events` joins to `deals` on the same key. The older names
`won_deal__source`, `won_deal__industry` and `won_deal__size_tier` still work
and return the same numbers. `leads` by `deal__source` is a different
question: it counts deals created in the period, won or not.
