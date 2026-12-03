"""Meridian's open pipeline is an exact stock: it accumulates leads and loses
closes, day by day and week by week, with no residual.

    open_deals[t] - open_deals[t-1] = leads[t] - closed_deals[t]
    closed_deals = deals_won + deals_lost

A stock-accumulation identity in a consumer (Breakdown's ``accumulates:``,
with the exit rate exits[t] / open_deals[t-1]) needs this to close on the
metrics it binds, including under a stall. Data-quality anomalies that drop
close dates or stage events break it, which is their signature, so this runs
on a world with a cycle slowdown and nothing else.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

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
]


def test_open_deals_accumulate_leads_less_closes_exactly():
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
