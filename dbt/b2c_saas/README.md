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
`subscriptions_up_for_renewal`, `churned_renewals`,
`voluntary_churned_subscriptions`, `involuntary_churned_subscriptions`,
`voluntary_churned_renewals`, `involuntary_churned_renewals`,
`voluntary_churn_rate`, `involuntary_churn_rate`,
`daily_voluntary_churn_rate`, `daily_involuntary_churn_rate`,
`cancellation_requests`, `daily_cancellation_request_rate`, `dau`, `wau`, `product_events`,
`revenue`, `payment_failure_rate`.

Common dimensions (where the grain allows): `plan`, `signup_channel`, `country`,
`device`, `channel`, `category`, `payment_method`, `status`.

### Churn

How a subscription ends in this data:

- **Cancel at period end (voluntary).** A subscriber who asks to cancel turns
  off auto-renew. That is a `cancel_request` event, and
  `subscriptions.cancel_requested_at`. The subscription stays active and paid
  until its next renewal date and ends there: a `cancel` event at the renewal
  instant, and `subscriptions.canceled_at`. Monthly and annual plans both work
  this way. A request whose renewal date is after the last day of data has no
  `cancel` yet, and the subscription is still `active`.
- **Payment failure (involuntary).** When every payment attempt on a renewal
  invoice fails, the subscription ends on the renewal date that invoice was
  issued on. There is a `cancel` event at that instant and no
  `cancel_request`. The invoice stays `open`.
- `subscriptions.cancel_reason` is `voluntary` or `payment_failed`. The marts
  carry it as `churn_type`: `voluntary` or `involuntary`.

So churn is always dated on a renewal date, and MRR and active subscriptions
drop on that date. The day a subscriber asked to cancel is a different date
and a different metric:

- `cancellation_requests` counts cancel requests on the day they were made
  (from `fct_cancellation_requests`). `daily_cancellation_request_rate` is
  requests over subscription-days. These are not churn. They lead it by up to
  a month on a monthly plan and up to a year on an annual plan.
- `churned_subscriptions` counts subscriptions on the day they ended. It is
  `voluntary_churned_subscriptions + involuntary_churned_subscriptions`.

Two churn rates, because they answer different questions.

- `customer_churn_rate` is renewal-based, and is the headline rate: of the
  subscriptions up for renewal in the period, the share that did not renew
  (`churned_renewals / subscriptions_up_for_renewal`). It comes from
  `fct_subscription_renewals`, built from `app_db.subscription_events` and
  `app_db.plans` (the reason a subscription ended is read from
  `app_db.subscriptions`):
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
    falls in it. It renewed if it was still active after that instant, and
    churned if it ended there
    (`tests/assert_subscriptions_end_on_a_renewal.sql`).
  - `voluntary_churn_rate` and `involuntary_churn_rate` split it and add up
    to it (`voluntary_churned_renewals` and `involuntary_churned_renewals`
    over the same denominator). Use these to split the rate. Grouping
    `customer_churn_rate` by `renewal__churn_type` splits the denominator as
    well, so every churned group reads 100%; the dimension is for the counts.
  - Dimensions: `renewal__plan` (the plan in force when the term ended),
    `renewal__billing_period` and `renewal__churn_type`. In White Cube about
    23% of annual renewals churn and about 3.8% of monthly renewals, so read
    the blended rate with the mix in mind or group by billing period. Annual
    subscribers ask to cancel at half the monthly hazard
    (`lifecycle.annual_churn_multiplier`), and most of their requests come in
    the 30 days before the renewal date
    (`lifecycle.annual_renewal_window_days` and `_share`).
  - Involuntary churn is about 0.3% of renewals
    (`lifecycle.dunning_failure_rate`), about 7% of all churn.
- `daily_churn_rate` is per-day: subscriptions that ended divided by
  subscription-days (`churned_subscriptions / subscription_day_count`). On
  one day it is the day's ends over the day's active subscriptions. Over a
  month it is still a rate per day (about 0.0011 where the renewal-based rate
  is about 0.04). `daily_voluntary_churn_rate` and
  `daily_involuntary_churn_rate` split it. Because a subscription ends on a
  renewal date, `churned_subscriptions` and `churned_renewals` are equal on
  every day; the two rates differ only in the denominator.

`tests/assert_renewals_reconcile_with_subscriptions.sql` recomputes the daily
renewals due and churned from the `app_db.subscriptions` row and compares.
`tests/assert_churn_reasons_match_events_and_invoices.sql` holds
`cancel_reason` to the event stream and to `billing.invoices`.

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
`cancel` event. A `cancel_request` keeps it on its plan and moves no MRR. Both models read the same events, so net new MRR over a window
equals the change in MRR across it
(`tests/assert_mrr_movements_telescope_to_mrr.sql`).
