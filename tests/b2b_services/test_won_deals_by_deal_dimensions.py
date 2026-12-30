"""Won-deal metrics can be grouped by the deal's dimensions.

``won_deals`` joins to ``deals`` on the ``deal`` entity, so ``deals_won`` and
``bookings`` answer ``--group-by deal__source`` (and ``deal__region``, which
the won-deals model does not carry as its own dimension). This builds the dbt
project on the smoke scenario, asks MetricFlow, and requires the counts and
sums recomputed from the raw ``crm.deals`` frame.

Requires the dbt extra (skipped otherwise).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess

import numpy as np
import pandas as pd
import pytest

from fake_companies.generate import write_generation

from .conftest import REPO_ROOT

MF = REPO_ROOT / ".venv" / "bin" / "mf"
DBT = REPO_ROOT / ".venv" / "bin" / "dbt"
DBT_DIR = REPO_ROOT / "dbt" / "b2b_services"
_available = importlib.util.find_spec("dbt") is not None and MF.exists() and DBT.exists()


def _mf(env: dict, metrics: list[str], group_by: str, out) -> pd.DataFrame:
    proc = subprocess.run(
        [str(MF), "query", "--metrics", ",".join(metrics), "--group-by", group_by, "--csv", out],
        cwd=DBT_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    return pd.read_csv(out).set_index(group_by).sort_index()


@pytest.mark.slow
@pytest.mark.skipif(not _available, reason="dbt extra / mf not installed")
def test_won_metrics_group_by_deal_dimensions(b2b_result, tmp_path):
    db = tmp_path / "world.duckdb"
    write_generation(b2b_result, db, sidecar_dir=tmp_path)
    env = {**os.environ, "DBT_PROFILES_DIR": str(DBT_DIR), "FAKE_DB": str(db)}
    build = subprocess.run(
        [str(DBT), "build", "--project-dir", str(DBT_DIR)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build.returncode == 0, build.stdout[-3000:] + build.stderr[-2000:]

    deals = b2b_result.frames["crm.deals"].drop_duplicates("deal_id")
    won = deals[deals["stage"] == "closed_won"]
    assert len(won) > 0

    for column in ("source", "industry", "size_tier", "region"):
        got = _mf(env, ["deals_won", "bookings"], f"deal__{column}", tmp_path / f"{column}.csv")
        want = won.groupby(column)["amount"].agg(["size", "sum"])
        assert list(got.index) == list(want.index), column
        assert (got["deals_won"].to_numpy() == want["size"].to_numpy()).all(), column
        assert np.allclose(got["bookings"].to_numpy(), want["sum"].to_numpy()), column

    # The model's own dimension name keeps working and returns the same split.
    old = _mf(env, ["deals_won"], "won_deal__source", tmp_path / "old.csv")
    new = _mf(env, ["deals_won"], "deal__source", tmp_path / "new.csv")
    assert (old["deals_won"].to_numpy() == new["deals_won"].to_numpy()).all()

    # win_rate has both of its sides joined to the deal, so it groups too.
    rate = _mf(
        env, ["win_rate", "deals_won", "closed_deals"], "deal__source", tmp_path / "rate.csv"
    )
    assert np.allclose(rate["win_rate"], rate["deals_won"] / rate["closed_deals"])
