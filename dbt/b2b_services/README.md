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
