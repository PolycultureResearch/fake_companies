"""Billing-term arithmetic shared by the lifecycle and billing builders.

A term is one calendar month on a monthly plan and one year on an annual plan,
counted from the subscription's paid start. Term k ends, and the subscription
is up for renewal, at paid start + k periods.
"""

from __future__ import annotations

import numpy as np

PERIOD_MONTHS = {"monthly": 1, "annual": 12}


def add_months(ts: np.ndarray, months: np.ndarray) -> np.ndarray:
    """``ts`` (datetime64[s]) moved ``months`` calendar months later.

    The time of day is kept. A day of the month the target month does not have
    becomes that month's last day (Jan 31 + 1 month is Feb 28 or 29), which is
    what DuckDB's ``timestamp + to_months(n)`` does, so the dbt models land on
    the same instants.
    """
    day = ts.astype("datetime64[D]")
    month = day.astype("datetime64[M]")
    day_of_month = (day - month.astype("datetime64[D]")).astype(np.int64)  # 0-based
    time_of_day = ts - day.astype("datetime64[s]")
    target = month + np.asarray(months, dtype=np.int64).astype("timedelta64[M]")
    target_first = target.astype("datetime64[D]")
    last_day = ((target + np.timedelta64(1, "M")).astype("datetime64[D]") - target_first).astype(
        np.int64
    ) - 1
    out_day = target_first + np.minimum(day_of_month, last_day).astype("timedelta64[D]")
    return out_day.astype("datetime64[s]") + time_of_day


def next_renewal_index(started: np.ndarray, period_m: np.ndarray, ts: np.ndarray) -> np.ndarray:
    """The smallest k >= 1 whose renewal instant, ``started`` + k periods, is
    after ``ts``. ``ts`` must not be before ``started``."""
    months = ts.astype("datetime64[M]").astype(np.int64) - started.astype("datetime64[M]").astype(
        np.int64
    )
    # k0 periods after the start is the last renewal in ts's calendar month or
    # before it; the answer is k0 if that instant is still after ts, else k0 + 1.
    k0 = months // period_m
    return k0 + (add_months(started, k0 * period_m) <= ts)
