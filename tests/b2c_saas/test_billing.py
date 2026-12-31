from __future__ import annotations

import pandas as pd
import pytest

from fake_companies.config import load_config
from fake_companies.generate import generate


@pytest.fixture(scope="module")
def smoke_run():
    cfg = load_config("configs/smoke_90d.yaml")
    return cfg, generate(cfg)


def test_fk_integrity(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    pay = r.frames["billing.payments"]
    subs = r.frames["app_db.subscriptions"]
    assert set(pay["invoice_id"]) <= set(inv["invoice_id"])
    assert set(inv["subscription_id"]) <= set(subs["subscription_id"])


def test_paid_subscriptions_have_invoices(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    subs = r.frames["app_db.subscriptions"]

    # Paid spells whose active window spans at least one 30-day period.
    paid = subs[subs["started_at"].notna() & subs["plan_id"].notna()].copy()
    end = pd.to_datetime(paid["canceled_at"]).fillna(
        pd.Timestamp(r.calendar.end) + pd.Timedelta(days=1)
    )
    span_days = (end - pd.to_datetime(paid["started_at"])).dt.total_seconds() / 86400.0
    spanning = paid.loc[span_days >= 30.0, "subscription_id"]

    invoiced = set(inv["subscription_id"])
    assert set(spanning) <= invoiced


def test_every_invoice_has_a_payment(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    pay = r.frames["billing.payments"]
    assert set(inv["invoice_id"]) <= set(pay["invoice_id"])


def test_payment_failure_rate_in_band(smoke_run):
    _, r = smoke_run
    pay = r.frames["billing.payments"]
    rate = (pay["status"] == "failed").mean()
    assert 0.02 <= rate <= 0.09, rate


def test_currency_distribution(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    counts = inv["currency"].value_counts()
    assert counts.idxmax() == "USD"
    assert (counts.index != "USD").any()


def test_amounts_positive_and_ids_unique(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    pay = r.frames["billing.payments"]
    assert (inv["amount"] > 0).all()
    assert (pay["amount"] > 0).all()
    assert inv["invoice_id"].is_unique
    assert pay["payment_id"].is_unique


def test_invoice_status_matches_payments(smoke_run):
    _, r = smoke_run
    inv = r.frames["billing.invoices"]
    pay = r.frames["billing.payments"]
    assert set(inv["status"]).issubset({"paid", "open"})
    succeeded = set(pay.loc[pay["status"] == "succeeded", "invoice_id"])
    paid_ids = set(inv.loc[inv["status"] == "paid", "invoice_id"])
    assert paid_ids == succeeded


@pytest.mark.slow
def test_open_invoices_are_the_failed_renewals():
    """An invoice stays open only when the lifecycle ended its subscription for
    non-payment, and every such subscription has that invoice: issued at the
    instant it ended, with every attempt failed."""
    cfg = load_config("configs/smoke_90d.yaml").model_copy(deep=True)
    cfg.lifecycle.dunning_failure_rate = 0.05
    r = generate(cfg)
    inv = r.frames["billing.invoices"]
    pay = r.frames["billing.payments"]
    subs = r.frames["app_db.subscriptions"]
    failed = subs[subs["cancel_reason"] == "payment_failed"]
    assert len(failed) > 5
    open_inv = inv[inv["status"] == "open"]
    assert sorted(open_inv["subscription_id"]) == sorted(failed["subscription_id"])
    ended_at = failed.set_index("subscription_id")["canceled_at"]
    assert (
        open_inv["issued_at"].to_numpy() == ended_at.loc[open_inv["subscription_id"]].to_numpy()
    ).all()
    attempts = pay[pay["invoice_id"].isin(open_inv["invoice_id"])]
    assert (attempts["status"] == "failed").all()
    assert attempts.groupby("invoice_id").size().between(2, 3).all()  # first try + 1-2 retries
    # a subscription that asked to cancel is not billed at the renewal it ends on
    voluntary = subs[subs["cancel_reason"] == "voluntary"]
    at_end = inv.merge(voluntary[["subscription_id", "canceled_at"]], on="subscription_id")
    assert not (at_end["issued_at"] == at_end["canceled_at"]).any()


def test_failure_code_nullity(smoke_run):
    _, r = smoke_run
    pay = r.frames["billing.payments"]
    ok = pay["status"] == "succeeded"
    assert pay.loc[ok, "failure_code"].isna().all()
    assert pay.loc[~ok, "failure_code"].notna().all()


def _expected_period_starts(subs: pd.DataFrame, plans: pd.DataFrame, timeline_end) -> pd.DataFrame:
    """Every period start a paid subscription should be invoiced on, computed
    with DuckDB's calendar arithmetic (the engine the dbt marts run on):
    paid start + k months (or years), for every k whose start is before the
    spell ends, and always k = 0. A subscription that ended for non-payment
    has one more: the invoice issued at the renewal instant it ended on."""
    import duckdb

    con = duckdb.connect()
    con.register("subs", subs)
    con.register("plans", plans)
    return con.execute(
        """
        with paid as (
            select
                s.subscription_id,
                cast(s.started_at as timestamp) as started_at,
                coalesce(cast(s.canceled_at as timestamp), cast(? as timestamp)) as end_at,
                coalesce(s.cancel_reason = 'payment_failed', false) as payment_failed,
                case when p.billing_period = 'annual' then 12 else 1 end as term_months
            from subs as s
            inner join plans as p on s.plan_id = p.plan_id
            where s.started_at is not null
        )
        select
            subscription_id,
            started_at + to_months(cast(k * term_months as integer)) as period_start,
            started_at + to_months(cast((k + 1) * term_months as integer)) as period_end
        from paid
        cross join generate_series(0, 400) as g (k)
        where k = 0
            or started_at + to_months(cast(k * term_months as integer)) < end_at
            -- the renewal invoice that was never collected, issued at the end
            or (payment_failed and started_at + to_months(cast(k * term_months as integer)) = end_at)
        order by 1, 2
        """,
        [timeline_end],
    ).df()


@pytest.mark.parametrize(
    "config",
    [
        "configs/smoke_90d.yaml",  # Jan to Mar 2024: Jan 29-31 starts renew on Feb 29
        pytest.param("configs/white_cube_b2c_app.yaml", marks=pytest.mark.slow),
    ],
)
def test_invoices_fall_on_calendar_anniversaries(config):
    """An invoice is issued at the paid start and on each calendar anniversary
    of it (monthly: same day of the month; annual: same date next year), at
    the same time of day, with a missing day becoming the month's last day.
    The generator's numpy month arithmetic must match DuckDB's exactly,
    because fct_subscription_renewals derives renewal instants in DuckDB."""
    r = generate(load_config(config))
    inv = r.frames["billing.invoices"].drop_duplicates("invoice_id")
    subs = r.frames["app_db.subscriptions"].drop_duplicates("subscription_id")
    plans = r.frames["app_db.plans"].drop_duplicates("plan_id")
    timeline_end = pd.Timestamp(r.calendar.end) + pd.Timedelta(days=1)

    want = _expected_period_starts(subs, plans, timeline_end)
    got = (
        inv[["subscription_id", "issued_at", "period_start", "period_end"]]
        .sort_values(["subscription_id", "issued_at"])
        .reset_index(drop=True)
    )
    assert len(got) == len(want)
    assert (got["subscription_id"].to_numpy() == want["subscription_id"].to_numpy()).all()
    assert (pd.to_datetime(got["issued_at"]).to_numpy() == want["period_start"].to_numpy()).all()
    assert (pd.to_datetime(got["period_start"]) == want["period_start"].dt.normalize()).all()
    assert (pd.to_datetime(got["period_end"]) == want["period_end"].dt.normalize()).all()


def test_add_months_clamps_to_month_end():
    import numpy as np

    from fake_companies.verticals.b2c_saas.entities.billing import _add_months

    start = np.array(
        ["2024-01-31T10:20:30", "2024-02-29T00:00:00", "2025-08-31T23:59:59"],
        dtype="datetime64[s]",
    )
    # Jan 31 -> Feb 29 (leap year), then Mar 31: anchored on the start day.
    assert _add_months(start[:1], np.array([1]))[0] == np.datetime64("2024-02-29T10:20:30")
    assert _add_months(start[:1], np.array([2]))[0] == np.datetime64("2024-03-31T10:20:30")
    assert _add_months(start[:1], np.array([13]))[0] == np.datetime64("2025-02-28T10:20:30")
    # Feb 29 + 1 year -> Feb 28; + 4 years -> Feb 29 again.
    assert _add_months(start[1:2], np.array([12]))[0] == np.datetime64("2025-02-28T00:00:00")
    assert _add_months(start[1:2], np.array([48]))[0] == np.datetime64("2028-02-29T00:00:00")
    # Aug 31 -> Sep 30 -> Oct 31, across a year end.
    assert _add_months(start[2:], np.array([1]))[0] == np.datetime64("2025-09-30T23:59:59")
    assert _add_months(start[2:], np.array([5]))[0] == np.datetime64("2026-01-31T23:59:59")
