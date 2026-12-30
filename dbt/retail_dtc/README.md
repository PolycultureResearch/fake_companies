# fake_companies_retail (retail_dtc dbt project)

Models the retail DTC raw tables (Alpenglow Supply Co. and friends):
staging views -> marts -> MetricFlow semantic layer. Same consumer contract
as every vertical: daily series via
`mf query --metrics <m> --group-by metric_time__day --csv`.

    FAKE_DB=../../out/alpenglow.duckdb dbt build
    mf validate-configs

## Definitions worth knowing

- `avg_fulfillment_days` is elapsed time: `delivered_at` minus `placed_at`, in
  days with fractions (36 hours is 1.5 days), averaged over delivered orders
  and bucketed by the day the order was placed. It does not count calendar
  days. `tests/assert_fulfillment_days_is_elapsed_time.sql` recomputes it from
  the raw tables.
