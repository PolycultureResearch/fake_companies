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

Deals lost and closed deals read the deal row too, through `fct_closed_deals`
(one row per deal whose stage is `closed_won` or `closed_lost`). Until
2026-12-30 they counted closing stage events, so a week of missing stage
events left them short while deals won was complete, and the win rate was
overstated for that week. Now deals won plus deals lost is closed deals on
every day, whatever happened to the stage events. The stage-entry counts
(`qualified_deals`, `proposals_sent`, `negotiations`) still count stage
events, so a stage-event sync gap still shows there.

`close_events` keeps the old count: closed-won and closed-lost stage events by
event date. It equals `closed_deals` when the stage-event feed is complete.
Under a sync gap it is short, and the open-pipeline identity written with
`close_events` as the outflow breaks for that week, which is the
data-quality example the identity used to give with `closed_deals`.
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

`win_rate` (`deals_won / closed_deals`), `deals_lost` and `closed_deals` can be
grouped the same way, because the `closed_deals` semantic model joins to
`deals` on the same key. It also has its own `closed_deal__outcome`,
`closed_deal__source`, `closed_deal__industry` and `closed_deal__size_tier`. The older names
`won_deal__source`, `won_deal__industry` and `won_deal__size_tier` still work
and return the same numbers. `leads` by `deal__source` is a different
question: it counts deals created in the period, won or not.
