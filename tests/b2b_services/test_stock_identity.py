"""Meridian's open pipeline is an exact stock: it accumulates leads and loses
closes, day by day and week by week, with no residual.

    open_deals[t] - open_deals[t-1] = leads[t] - closed_deals[t]
    closed_deals = deals_won + deals_lost

Its value is the count times the mean value of an open deal, exactly, at
day and at week grain:

    open_pipeline_value = open_deals * avg_open_deal_value

A stock-accumulation identity in a consumer (Breakdown's ``accumulates:``,
with the exit rate exits[t] / open_deals[t-1]) needs this to close on the
metrics it binds, including under a stall. A data-quality anomaly that drops
stage events breaks it, which is its signature, so the first tests run on a
world with a cycle slowdown and nothing else. A null close date on the deal
row does not break it: fct_deals takes the close from the stage event (the
last test).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

from fake_companies.config import load_config
from fake_companies.config.schema import ScriptedAnomaly, Window
from fake_companies.generate import generate
from fake_companies.semantic import SemanticLayer
from fake_companies.verticals import get_vertical

ROOT = Path(__file__).resolve().parents[2]
METRICS = [
    "open_deals",
    "leads",
    "closed_deals",
    "deals_won",
    "deals_lost",
    "deal_days_at_risk",
    "deal_exit_rate",
    "open_pipeline_value",
    "avg_open_deal_value",
]


@pytest.fixture(scope="module")
def stall_world():
    cfg = load_config(ROOT / "configs" / "smoke_b2b_90d.yaml")
    start = cfg.timeline.start + dt.timedelta(days=35)
    stall = ScriptedAnomaly(
        name="stall",
        kind="rate",
        type="level_shift",
        target="cycle_time_scale",
        window=Window(start=start, end=start + dt.timedelta(days=20)),
        magnitude=1.6,
    )
    cfg = cfg.model_copy(
        update={"anomalies": cfg.anomalies.model_copy(update={"scripted": [stall]})}
    )
    result = generate(cfg)
    layer = SemanticLayer.for_vertical(get_vertical(cfg.company.vertical))
    series = layer.series(result.frames, result.tables, result.calendar, metrics=METRICS)
    day = series[series["dimension"].isna()].pivot(index="date", columns="metric", values="v")
    day.index = pd.to_datetime(day.index)
    return layer, day, start


def test_open_deals_accumulate_leads_less_closes_exactly(stall_world):
    _, day, start = stall_world
    assert day["closed_deals"].sum() > 0 and day["open_deals"].max() > 0

    assert (day["deals_won"] + day["deals_lost"] == day["closed_deals"]).all()
    # The first day has no yesterday: everything open then was created then.
    assert day["open_deals"].iloc[0] == day["leads"].iloc[0] - day["closed_deals"].iloc[0]
    daily = day["open_deals"].diff() - (day["leads"] - day["closed_deals"])
    assert (daily.iloc[1:] == 0).all(), daily[daily != 0]
    # The exit rate's denominator is yesterday's open deals, measured (not
    # implied by the identity), and the rate is closes over it: the hazard
    # Breakdown derives for the Form R stock, by the same name.
    assert day["deal_days_at_risk"].iloc[0] == 0
    assert (day["deal_days_at_risk"].iloc[1:] == day["open_deals"].shift(1).iloc[1:]).all()
    implied = day["closed_deals"] / day["open_deals"].shift(1)
    assert (day["deal_exit_rate"] - implied).abs().iloc[1:].max() < 1e-12

    # At week grain (stock: the week's last day; flows: the week's sum).
    week = pd.DataFrame(
        {
            "open": day["open_deals"].resample("W-SUN").last(),
            "inflow": day["leads"].resample("W-SUN").sum(),
            "exits": day["closed_deals"].resample("W-SUN").sum(),
        }
    )
    weekly = week["open"].diff() - (week["inflow"] - week["exits"])
    assert (weekly.iloc[1:] == 0).all(), weekly[weekly != 0]
    # The stall shows as a lower exit rate (exits over last week's open deals).
    rate = week["exits"] / week["open"].shift(1)
    in_stall = (rate.index >= pd.Timestamp(start)) & (
        rate.index <= pd.Timestamp(start) + pd.Timedelta(days=27)
    )
    assert rate[in_stall].mean() < rate[~in_stall].iloc[3:].mean()


def test_open_pipeline_value_is_count_times_mean_value(stall_world):
    """open_pipeline_value = open_deals * avg_open_deal_value, the formula the
    canonical tree declares. Both inputs are snapshots (week value = the last
    day's), and MetricFlow computes a ratio from its inputs' week values, so
    the mean at week grain is the last day's value over the last day's count
    and the product closes to floating precision."""
    from fake_companies.verticals.b2b_services.metrics import STOCK_METRICS

    layer, day, _ = stall_world
    assert layer.metricflow_week("avg_open_deal_value") == "ratio_of_week_inputs"
    assert layer.metricflow_week("open_pipeline_value") == "last_day"
    assert layer.metricflow_week("open_deals") == "last_day"
    assert layer.matches_metricflow_week("avg_open_deal_value", STOCK_METRICS)

    open_days = day[day["open_deals"] > 0]
    assert len(open_days) > 60
    product = open_days["open_deals"] * open_days["avg_open_deal_value"]
    assert ((product - open_days["open_pipeline_value"]).abs() <= 1e-9 * product).all()

    # At week grain every term is the week-end day's (the ratio's inputs are
    # last-day values, asserted above), not an average of the days.
    last = day.resample("W-SUN").last().dropna()
    weekly = last["open_deals"] * last["avg_open_deal_value"] - last["open_pipeline_value"]
    assert (weekly.abs() <= 1e-9 * last["open_pipeline_value"]).all()


def test_a_null_close_date_neither_drops_a_win_nor_stays_open():
    """crm.deals.closed_at fails to load for half the deals created over two
    weeks. fct_deals takes the close from the closed_won / closed_lost stage
    event, so every won deal is still counted, on its close day, and every
    closed deal leaves the open pipeline: the stock identity closes exactly."""
    cfg = load_config(ROOT / "configs" / "smoke_b2b_90d.yaml")
    start = cfg.timeline.start + dt.timedelta(days=20)
    nulls = ScriptedAnomaly(
        name="closed_at_nulls",
        kind="dq",
        type="null_spike",
        target="crm.deals",
        window=Window(start=start, end=start + dt.timedelta(days=13)),
        magnitude=0.5,
        params={"column": "closed_at"},
    )
    cfg = cfg.model_copy(
        update={"anomalies": cfg.anomalies.model_copy(update={"scripted": [nulls]})}
    )
    result = generate(cfg)
    deals = result.frames["crm.deals"]
    events = result.frames["crm.deal_stage_events"]
    closed = deals["stage"].isin(["closed_won", "closed_lost"])
    lost_dates = deals[closed & deals["closed_at"].isna()]
    assert len(lost_dates) > 20, "the fault must hit closed deals"
    assert (lost_dates["stage"] == "closed_won").any(), "and at least one won deal"

    layer = SemanticLayer.for_vertical(get_vertical(cfg.company.vertical))
    series = layer.series(
        result.frames,
        result.tables,
        result.calendar,
        metrics=["open_deals", "leads", "closed_deals", "deals_won", "bookings"],
    )
    day = series[series["dimension"].isna()].pivot(index="date", columns="metric", values="v")
    day.index = pd.to_datetime(day.index)

    # Won deals and bookings per day, from the stage events alone.
    won = events[events["stage"] == "closed_won"].merge(deals[["deal_id", "amount"]], on="deal_id")
    won_day = pd.to_datetime(won["occurred_at"]).dt.normalize()
    expect_won = won.groupby(won_day).size().reindex(day.index, fill_value=0)
    expect_bookings = won.groupby(won_day)["amount"].sum().reindex(day.index, fill_value=0.0)
    assert (day["deals_won"] == expect_won).all()
    assert ((day["bookings"] - expect_bookings).abs() < 1e-6).all()

    # No closed deal stays in the pipeline: the stock moves by leads less closes.
    residual = day["open_deals"].diff() - (day["leads"] - day["closed_deals"])
    assert (residual.iloc[1:] == 0).all()


def test_a_stage_event_sync_gap_does_not_drop_closed_deals():
    """crm.deal_stage_events loses half its rows for a week. Deals lost and
    closed deals read the deal row, as deals won does, so every close is still
    counted on its close day, won plus lost is closed, and the stock identity
    closes exactly. A count of the closing stage events would be short."""
    cfg = load_config(ROOT / "configs" / "smoke_b2b_90d.yaml")
    start = cfg.timeline.start + dt.timedelta(days=40)
    gap = ScriptedAnomaly(
        name="sync_gap",
        kind="dq",
        type="volume_dropout",
        target="crm.deal_stage_events",
        window=Window(start=start, end=start + dt.timedelta(days=6)),
        magnitude=0.5,
    )
    cfg = cfg.model_copy(update={"anomalies": cfg.anomalies.model_copy(update={"scripted": [gap]})})
    result = generate(cfg)
    deals = result.frames["crm.deals"]
    events = result.frames["crm.deal_stage_events"]
    closed = deals[deals["stage"].isin(["closed_won", "closed_lost"])]
    close_events = events[events["stage"].isin(["closed_won", "closed_lost"])]
    missing = closed[~closed["deal_id"].isin(close_events["deal_id"])]
    assert len(missing) > 10, "the fault must drop closing stage events"
    assert set(missing["stage"]) == {"closed_won", "closed_lost"}

    layer = SemanticLayer.for_vertical(get_vertical(cfg.company.vertical))
    series = layer.series(
        result.frames,
        result.tables,
        result.calendar,
        metrics=["open_deals", "leads", "closed_deals", "deals_won", "deals_lost", "close_events"],
    )
    day = series[series["dimension"].isna()].pivot(index="date", columns="metric", values="v")
    day.index = pd.to_datetime(day.index)

    close_day = pd.to_datetime(closed["closed_at"]).dt.normalize()
    expect = closed.groupby(close_day).size().reindex(day.index, fill_value=0)
    assert (day["closed_deals"] == expect).all()
    assert day["closed_deals"].sum() > len(close_events)

    # close_events keeps the count of stage events, so it is short in the gap
    # week only, and the identity written with it breaks there and nowhere else.
    assert day["close_events"].sum() == len(close_events)
    short = day["closed_deals"] - day["close_events"]
    in_gap = (day.index >= pd.Timestamp(start)) & (
        day.index <= pd.Timestamp(start) + pd.Timedelta(days=6)
    )
    assert short[in_gap].sum() == len(missing) and (short[~in_gap] == 0).all()
    broken = day["open_deals"].diff() - (day["leads"] - day["close_events"])
    assert (broken.iloc[1:][in_gap[1:]] != 0).any() and (broken.iloc[1:][~in_gap[1:]] == 0).all()
    assert (day["deals_won"] + day["deals_lost"] == day["closed_deals"]).all()

    residual = day["open_deals"].diff() - (day["leads"] - day["closed_deals"])
    assert (residual.iloc[1:] == 0).all()
