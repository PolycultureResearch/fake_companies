# fake_companies dbt project

Companion dbt-duckdb project that models the raw source tables the generator
writes (`ad_platform`, `web`, `app_db`, `billing`, `product`) into a
staging -> marts -> MetricFlow semantic layer. Consumers (Breakdown, Tremor KPI
mode) fetch daily metric series via
`mf query --metrics <m> --group-by metric_time__day --csv`.

## Layout

- `models/staging/` — one `stg_<table>` view per raw table (light rename/cast,
  deduplicated by PK, `_loaded_at` exposed). `sources.yml` declares every raw
  source with `_loaded_at` freshness.
- `models/marts/` — dimension/fact tables: `dim_users`, `dim_plans`,
  `fct_sessions`, `fct_signups`, `fct_trials`, `fct_mrr_movements`,
  `fct_subscription_days`, `fct_subscription_renewals`, `fct_invoices`,
  `fct_payments`, `fct_activity_days`,
  plus `metricflow_time_spine`.
- `models/semantic/` — MetricFlow semantic models (`semantic_models.yml`) and
  metrics (`metrics.yml`).
- `tests/assert_subscription_days_reconciles.sql` — singular reconciliation
  test: `fct_subscription_days` active-subs / MRR must match an independent
  raw-SQL recomputation for a sample of days.
- `tests/assert_mrr_movements_telescope_to_mrr.sql` — singular test: on every
  day, MRR equals the running total of `fct_mrr_movements.movement_amount`.

## Point dbt at a database

The DuckDB profile reads the `FAKE_DB` env var (default `../../out/white_cube.duckdb`).
dbt materializes its models into `main_staging` / `main_marts` schemas inside
that same DuckDB file. Generate a database first:

```bash
# from the repo root
uv sync --extra dbt
.venv/bin/fake-companies generate --config configs/smoke_90d.yaml --out out/smoke.duckdb
# or the full 2-year scenario:
.venv/bin/fake-companies generate --config configs/white_cube_b2c_app.yaml --out out/white_cube.duckdb
```

## Build + test (M5 gate)

```bash
# from the repo root
DBT_PROFILES_DIR=$(pwd)/dbt FAKE_DB=$(pwd)/out/smoke.duckdb \
  .venv/bin/dbt build --project-dir dbt
```

All models + tests should be green (includes the `fct_subscription_days`
reconciliation test).

## Semantic layer (M6 gate)

MetricFlow reads the compiled manifest, so `dbt parse` (or `dbt build`) must run
after any YAML edit. Run `mf` from inside `dbt/`:

```bash
cd dbt
export DBT_PROFILES_DIR=$(pwd)
export FAKE_DB=$(cd .. && pwd)/out/smoke.duckdb

../.venv/bin/dbt parse
../.venv/bin/mf validate-configs

# Breakdown's exact fetch path — daily series for one metric:
../.venv/bin/mf query --metrics mrr --group-by metric_time__day \
  --start-time 2024-01-01 --end-time 2024-03-30 --csv /tmp/mrr.csv
```

## Metrics

`marketing_spend`, `sessions`, `signups`, `signup_sessions`, `visit_signup_rate`, `trials_started`,
`trial_conversion_rate`, `new_subscriptions`, `churned_subscriptions`,
`active_subscriptions`, `mrr`, `new_mrr`, `expansion_mrr`, `contraction_mrr`,
`churned_mrr`, `arpu`, `customer_churn_rate`, `daily_churn_rate`,
`subscriptions_up_for_renewal`, `churned_renewals`, `dau`, `wau`, `product_events`,
`revenue`, `payment_failure_rate`.

Common dimensions (where the grain allows): `plan`, `signup_channel`, `country`,
`device`, `channel`, `category`, `payment_method`, `status`.

### Churn

Two rates, because they answer different questions.

- `customer_churn_rate` is renewal-based, and is the headline rate: of the
  subscriptions up for renewal in the period, the share that had cancelled
  (`churned_renewals / subscriptions_up_for_renewal`). It comes from
  `fct_subscription_renewals`, built from `app_db.subscription_events` and
  `app_db.plans`:
  - A subscription's paid term starts at its `trial_convert`, `direct_convert`
    or `resurrect` event. A resurrect opens a new `subscription_id`, so it
    starts a new first term.
  - A term is one calendar month on a monthly plan and one year on an annual
    plan, so a renewal falls on the anniversary of the paid start: the same
    day of the month (or the same date next year) at the same time of day.
    A day the month does not have becomes the month's last day: a Jan 31
    start renews Feb 28 or 29, then Mar 31, and a Feb 29 start renews Feb 28
    in a common year. Renewal `k` falls on paid start + `k` periods, always
    counted from the paid start. `billing.invoices` is issued on the same
    instants (`tests/assert_renewals_match_invoice_periods.sql`). Upgrades and downgrades change the plan and leave the renewal
    dates where they were; they never switch billing period in this data
    (`tests/assert_plan_changes_keep_billing_period.sql` fails if one does).
  - A subscription is up for renewal in a period when one of its renewal dates
    falls in it. It renewed if it was still active at that instant, and
    churned if it cancelled during the term.
  - A cancel is counted once, on the renewal date it prevented, not on the day
    of the cancel. A cancel whose renewal date is after the last day of data
    is not counted yet.
  - Dimensions: `renewal__plan` (the plan in force when the term ended) and
    `renewal__billing_period`. Annual renewals churn at about ten times the
    monthly rate, since a year gives twelve times as long to cancel, so read
    the blended rate with the mix in mind or group by billing period.
- `daily_churn_rate` is per-day: cancels divided by subscription-days
  (`churned_subscriptions / subscription_day_count`). On one day it is the
  day's cancels over the day's active subscriptions. Over a month it is still
  a rate per day (about 0.0013 where the renewal-based rate is about 0.04).
  Cancels count on the day they happen, so this is the one for breakdowns,
  day-level series and anomaly detection.

`tests/assert_renewals_reconcile_with_subscriptions.sql` recomputes the daily
renewals due and churned from the `app_db.subscriptions` row and compares.

### Active users

`fct_activity_days` has one row per active user per day.

- `dau` is the distinct users active on a day. Over a week, a month or any
  window longer than a day it is the average of the daily values:
  `active_user_days` (rows) divided by `days_with_activity` (distinct days with
  a row). It is never the distinct users of the whole period. Grouped by a
  dimension, a day on which a group had no active user at all has no row, so
  it is left out of that group's average (in White Cube this happens for
  `plan`, `country` and `device` only in the first two months of the timeline).
- `wau` is the distinct users over the trailing 7 days ending on a day. By week
  or month it is the value on the period's last day. MetricFlow refuses it
  without `metric_time` in the group-by.
- `paying_active_users` is a plain distinct count: over a month it is the
  distinct paying users active at any time in the month.

### MRR movement semantics

MRR uses monthly-equivalent price (annual plans contribute `price / 12`).
`fct_mrr_movements` buckets subscription events: `trial_convert` /
`direct_convert` / `resurrect` -> new, `upgrade` -> expansion, `downgrade` ->
contraction, `cancel` -> churned.
`fct_subscription_days` reconstructs each subscription's active plan over time
from the event stream (the raw `subscriptions.plan_id` is only the final plan)
and explodes it across the time spine, one row per active subscription per day.
A subscription is on a plan from a `trial_convert`, a `direct_convert` (a paid
start with no trial), a `resurrect`, an `upgrade` or a `downgrade`, until its
next event. Both models read the same events, so net new MRR over a window
equals the change in MRR across it
(`tests/assert_mrr_movements_telescope_to_mrr.sql`).
