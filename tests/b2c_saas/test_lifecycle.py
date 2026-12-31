from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from fake_companies.config import load_config
from fake_companies.generate import generate
from fake_companies.verticals.b2c_saas.entities.plans import build_plan_index


@pytest.fixture(scope="module")
def smoke_run():
    cfg = load_config("configs/smoke_90d.yaml")
    return cfg, generate(cfg)


def _mrr(idx, pid):
    return 0.0 if pd.isna(pid) else idx.monthly_price(int(pid))


def test_mrr_movements_telescope(smoke_run):
    cfg, r = smoke_run
    idx = build_plan_index(cfg)
    ev = r.frames["app_db.subscription_events"]
    subs = r.frames["app_db.subscriptions"]
    movement = sum(
        _mrr(idx, t) - _mrr(idx, f) for f, t in zip(ev["from_plan_id"], ev["to_plan_id"])
    )
    final_mrr = sum(
        idx.monthly_price(int(p)) for p in subs.loc[subs.status == "active", "plan_id"].dropna()
    )
    assert abs(movement - final_mrr) < 1e-6


def test_spell_and_event_integrity(smoke_run):
    cfg, r = smoke_run
    subs = r.frames["app_db.subscriptions"]
    ev = r.frames["app_db.subscription_events"]
    assert subs["subscription_id"].is_unique
    assert ev["event_id"].is_unique
    # every event references an existing subscription, and vice versa
    assert set(ev["subscription_id"]) <= set(subs["subscription_id"])
    assert set(subs["subscription_id"]) == set(ev["subscription_id"])
    # canceled spells have a canceled_at; active spells do not
    canceled = subs[subs.status == "canceled"]
    active = subs[subs.status == "active"]
    assert canceled["canceled_at"].notna().all()
    assert active["canceled_at"].isna().all()
    # active/started spells reference a real paid plan
    assert active["plan_id"].notna().all()
    # no empty spells: every spell has a trial_start or a paid start (catches
    # event-aliasing bugs that split a trial spell across subscription ids)
    assert (subs["trial_start_at"].notna() | subs["started_at"].notna()).all()


def test_status_values_valid(smoke_run):
    cfg, r = smoke_run
    subs = r.frames["app_db.subscriptions"]
    assert set(subs["status"]).issubset({"trialing", "active", "canceled"})


def test_trial_conversion_matches_config(smoke_run):
    cfg, r = smoke_run
    ev = r.frames["app_db.subscription_events"]
    n_trials = int((ev["event_type"] == "trial_start").sum())
    n_conv = int((ev["event_type"] == "trial_convert").sum())
    phat = n_conv / n_trials
    p = cfg.lifecycle.trial_convert
    se = (p * (1 - p) / n_trials) ** 0.5
    assert abs(phat - p) < 5 * se, (phat, p)


@pytest.mark.slow
def test_churn_hazard_matches_config():
    # Clean single-plan setup (monthly billing, no upgrade/downgrade/resurrect,
    # no payment failures) so the monthly cancel-request hazard is directly
    # measurable from converted spells. The hazard is on the request, which is
    # what leaves the at-risk set: the subscription itself ends later, on its
    # renewal date.
    base = load_config("configs/smoke_90d.yaml")
    cfg = base.model_copy(deep=True)
    cfg.timeline.days = 480
    cfg.timeline.end = None
    cfg.plans.plan_mix = {"basic": 1.0}
    cfg.plans.annual_share = 0.0  # annual subscribers have their own hazard
    cfg.lifecycle.dunning_failure_rate = 0.0
    cfg.lifecycle.monthly_upgrade = 0.0
    cfg.lifecycle.monthly_downgrade = 0.0
    cfg.lifecycle.monthly_resurrect = 0.0
    cfg.anomalies.scripted = []
    cfg.anomalies.surprise = None

    r = generate(cfg)
    subs = r.frames["app_db.subscriptions"]
    start = cfg.timeline.start
    n_months = int(np.ceil(cfg.timeline.n_days / 30))

    converted = subs[subs["started_at"].notna()].copy()
    start_month = (pd.to_datetime(converted["started_at"]) - pd.Timestamp(start)).dt.days // 30
    canceled = converted["cancel_requested_at"].notna()
    end_month = np.where(
        canceled,
        (pd.to_datetime(converted["cancel_requested_at"]) - pd.Timestamp(start)).dt.days // 30,
        n_months - 1,
    )
    exposures = np.maximum(0, end_month - start_month.to_numpy())
    total_exposures = int(exposures.sum())
    total_cancels = int(canceled.sum())
    hazard = total_cancels / total_exposures
    target = cfg.lifecycle.monthly_churn["basic"]
    se = (target * (1 - target) / total_exposures) ** 0.5
    assert abs(hazard - target) < 5 * se, (hazard, target, total_exposures)


def _paid_with_terms(r) -> pd.DataFrame:
    """Paid subscriptions with their term length in months."""
    subs = r.frames["app_db.subscriptions"]
    plans = r.frames["app_db.plans"]
    paid = subs[subs["started_at"].notna()].merge(plans[["plan_id", "billing_period"]])
    paid["term_months"] = np.where(paid["billing_period"] == "annual", 12, 1)
    return paid


def _renewal_after(paid: pd.DataFrame, ts_col: str, strictly: bool) -> pd.Series:
    """The first renewal instant after ``ts_col`` (or at it, when not
    ``strictly``), computed with DuckDB's month arithmetic, the engine the dbt
    marts run on."""
    import duckdb

    con = duckdb.connect()
    con.register("paid", paid[["subscription_id", "started_at", ts_col, "term_months"]])
    cmp = ">" if strictly else ">="
    out = con.execute(
        f"""
        select subscription_id, min(started_at + to_months(cast(k * term_months as integer))) as r
        from paid cross join generate_series(1, 400) as g (k)
        where started_at + to_months(cast(k * term_months as integer)) {cmp} {ts_col}
        group by 1
        """
    ).df()
    return paid[["subscription_id"]].merge(out, how="left")["r"]


@pytest.fixture(scope="module")
def long_run():
    """Sixteen months, so annual subscribers reach a renewal."""
    cfg = load_config("configs/smoke_90d.yaml").model_copy(deep=True)
    cfg.timeline.days = 480
    cfg.timeline.end = None
    cfg.lifecycle.dunning_failure_rate = 0.02  # enough failures to test
    cfg.anomalies.scripted = []
    cfg.anomalies.surprise = None
    return cfg, generate(cfg)


@pytest.mark.slow
def test_cancel_takes_effect_at_period_end(long_run):
    """A cancel request does not end the subscription. It ends at the first
    renewal after the request, and stays active when that is after the data."""
    cfg, r = long_run
    paid = _paid_with_terms(r)
    requested = paid[paid["cancel_requested_at"].notna()].reset_index(drop=True)
    assert len(requested) > 100
    assert (requested["cancel_requested_at"] > requested["started_at"]).all()
    want_end = _renewal_after(requested, "cancel_requested_at", strictly=True)
    timeline_end = pd.Timestamp(r.calendar.end) + pd.Timedelta(days=1)
    ended = requested["canceled_at"].notna().to_numpy()
    # ended exactly on that renewal, with the reason recorded
    assert (requested.loc[ended, "canceled_at"].to_numpy() == want_end[ended].to_numpy()).all()
    assert (requested.loc[ended, "cancel_reason"] == "voluntary").all()
    assert (requested.loc[ended, "status"] == "canceled").all()
    # not ended: the renewal is after the timeline, and the subscription is active
    assert (want_end[~ended] >= timeline_end).all()
    assert (requested.loc[~ended, "status"] == "active").all()
    assert requested.loc[~ended, "cancel_reason"].isna().all()
    assert ended.any() and (~ended).any()
    # both billing periods wait for the renewal
    assert set(requested.loc[ended, "billing_period"]) == {"monthly", "annual"}


@pytest.mark.slow
def test_events_carry_the_request_and_the_end(long_run):
    cfg, r = long_run
    ev = r.frames["app_db.subscription_events"]
    subs = r.frames["app_db.subscriptions"].set_index("subscription_id")
    req = ev[ev["event_type"] == "cancel_request"].set_index("subscription_id")
    end = ev[ev["event_type"] == "cancel"].set_index("subscription_id")
    assert req.index.is_unique and end.index.is_unique
    # a request keeps the plan, so it moves no MRR
    assert (req["from_plan_id"] == req["to_plan_id"]).all()
    assert (req["occurred_at"] == subs.loc[req.index, "cancel_requested_at"]).all()
    assert (end["occurred_at"] == subs.loc[end.index, "canceled_at"]).all()
    # nothing happens to a subscription between its request and its end
    last_other = (
        ev[~ev["event_type"].isin(["cancel_request", "cancel"])]
        .groupby("subscription_id")["occurred_at"]
        .max()
    )
    assert (last_other.reindex(req.index) < req["occurred_at"]).all()
    # a cancel has a request before it unless payment failed
    reason = subs.loc[end.index, "cancel_reason"]
    assert set(reason) == {"voluntary", "payment_failed"}
    assert set(end.index[reason == "voluntary"]) <= set(req.index)
    assert not set(end.index[reason == "payment_failed"]) & set(req.index)


@pytest.mark.slow
def test_payment_failure_ends_the_subscription_on_a_renewal(long_run):
    cfg, r = long_run
    paid = _paid_with_terms(r)
    failed = paid[paid["cancel_reason"] == "payment_failed"].reset_index(drop=True)
    assert len(failed) > 20
    assert failed["cancel_requested_at"].isna().all()
    assert (failed["status"] == "canceled").all()
    # the end is a renewal instant of the subscription
    on_renewal = _renewal_after(failed, "canceled_at", strictly=False)
    assert (failed["canceled_at"].to_numpy() == on_renewal.to_numpy()).all()
    # the rate: failures over renewals that tried to collect (renewal invoices)
    inv = r.frames["billing.invoices"].merge(
        paid[["subscription_id", "started_at"]], on="subscription_id"
    )
    renewal_invoices = int((inv["issued_at"] != inv["started_at"]).sum())
    p = cfg.lifecycle.dunning_failure_rate
    se = (p * (1 - p) / renewal_invoices) ** 0.5
    assert abs(len(failed) / renewal_invoices - p) < 5 * se, (len(failed), renewal_invoices)


@pytest.mark.slow
def test_no_dunning_failures_means_no_passive_churn():
    cfg = load_config("configs/smoke_90d.yaml").model_copy(deep=True)
    cfg.lifecycle.dunning_failure_rate = 0.0
    r = generate(cfg)
    subs = r.frames["app_db.subscriptions"]
    assert not (subs["cancel_reason"] == "payment_failed").any()
    assert (r.frames["billing.invoices"]["status"] == "paid").all()


@pytest.mark.slow
def test_annual_subscribers_churn_less_and_decide_near_renewal():
    """Per renewal, an annual subscriber churns at about what the annual
    multiplier implies, and most of their cancel requests come in the window
    before the renewal date."""
    cfg = load_config("configs/smoke_90d.yaml").model_copy(deep=True)
    cfg.timeline.days = 900
    cfg.timeline.end = None
    cfg.plans.plan_mix = {"basic": 1.0}
    cfg.plans.annual_share = 0.6
    cfg.lifecycle.dunning_failure_rate = 0.0
    cfg.lifecycle.monthly_upgrade = 0.0
    cfg.lifecycle.monthly_downgrade = 0.0
    cfg.lifecycle.monthly_resurrect = 0.0
    cfg.anomalies.scripted = []
    cfg.anomalies.surprise = None
    lc = cfg.lifecycle
    r = generate(cfg)

    paid = _paid_with_terms(r)
    annual = paid[paid["billing_period"] == "annual"].reset_index(drop=True)
    timeline_end = pd.Timestamp(r.calendar.end) + pd.Timedelta(days=1)
    first_renewal = annual["started_at"] + pd.DateOffset(years=1)
    # annual subscribers whose first renewal came due
    due = annual[(first_renewal < timeline_end).to_numpy()]
    assert len(due) > 300
    churned = due["canceled_at"].notna() & (
        due["canceled_at"] <= due["started_at"] + pd.DateOffset(years=1)
    )
    rate = churned.mean()
    # The request hazard runs from the 30-day bucket after the paid start, so
    # the first term has between 11 and 12 months of it.
    monthly_equiv = lc.monthly_churn["basic"] * lc.annual_churn_multiplier
    low = 1 - (1 - monthly_equiv) ** 11
    high = 1 - (1 - monthly_equiv) ** 12
    se = (high * (1 - high) / len(due)) ** 0.5
    assert low - 4 * se < rate < high + 4 * se, (rate, low, high)
    # well under what a monthly subscriber compounds to over a year
    assert rate < 1 - (1 - lc.monthly_churn["basic"]) ** 12

    lost = due[churned.to_numpy()]
    days_before = (
        (lost["started_at"] + pd.DateOffset(years=1)).dt.normalize()
        - lost["cancel_requested_at"].dt.normalize()
    ).dt.days
    in_window = (days_before <= lc.annual_renewal_window_days).mean()
    share = lc.annual_renewal_window_share
    se = (share * (1 - share) / len(lost)) ** 0.5
    # weekly ticks blur the window edge by a few days
    assert abs(in_window - share) < 4 * se + 0.05, (in_window, share)
