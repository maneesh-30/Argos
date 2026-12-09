import json
import math

import numpy as np
import pandas as pd
import pytest

from argos import backtest as bt
from argos.data.universe import BENCHMARK

TICKERS = ["AAA.NS", "BBB.NS"]


@pytest.fixture(scope="module")
def synth():
    """Synthetic random-walk prices: 720 business days, two stocks plus the benchmark."""
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2020-01-01", periods=720)
    cols = TICKERS + [BENCHMARK]
    rets = rng.normal(0.0003, 0.015, size=(len(idx), len(cols)))
    close = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx, columns=cols)
    volume = pd.DataFrame(rng.integers(1_000, 5_000, size=close.shape), index=idx, columns=cols).astype(float)
    return close, volume


def test_no_look_ahead_forecasts_ignore_future_prices(synth):
    close, volume = synth
    cut = 600
    rng = np.random.default_rng(1)
    close2, volume2 = close.copy(), volume.copy()
    close2.iloc[cut + 1 :] *= rng.uniform(0.3, 3.0, size=close2.iloc[cut + 1 :].shape)  # wreck the future
    volume2.iloc[cut + 1 :] *= 50
    for i in (530, 570, cut):
        for t in TICKERS:
            a = bt.forecast_as_of(t, close, volume, i)
            b = bt.forecast_as_of(t, close2, volume2, i)
            assert (
                a["p"] == b["p"]
                and a["base_rate"] == b["base_rate"]
                and a["as_of"] == str(close.index[i].date())
            )
            assert bt.historical_base_rate(close, t, i) == bt.historical_base_rate(close2, t, i)


def test_walk_forward_past_rows_unchanged_and_outcomes_correct(synth):
    close, volume = synth
    df = bt.walk_forward(close, volume, tickers=TICKERS, min_history=524, step=20)
    assert len(df) > 0 and set(df["ticker"]) == set(TICKERS)
    # Changing prices after the last rebalance date's outcome window leaves every row alone...
    last_i = close.index.get_loc(pd.Timestamp(df["date"].max()))
    close2 = close.copy()
    close2.iloc[last_i + bt.HORIZON + 1 :] *= 2
    pd.testing.assert_frame_equal(
        df, bt.walk_forward(close2, volume, tickers=TICKERS, min_history=524, step=20)
    )
    # ...and the outcome is the realised 20-day relative return.
    r = df.iloc[0]
    i = close.index.get_loc(pd.Timestamp(r["date"]))
    rel = (close[r["ticker"]].iloc[i + 20] / close[r["ticker"]].iloc[i] - 1) - (
        close[BENCHMARK].iloc[i + 20] / close[BENCHMARK].iloc[i] - 1
    )
    assert r["fwd_rel"] == pytest.approx(rel, abs=1e-4) and r["beat"] == int(rel > 0)
    assert bt.outcome(TICKERS[0], close, len(close) - 5) is None  # window not finished -> no outcome


def test_brier_logloss_skill_hit_rate_toy():
    p, y = [1.0, 0.0, 0.5, 0.8], [1, 0, 1, 0]
    assert bt.brier(p, y) == pytest.approx((0 + 0 + 0.25 + 0.64) / 4)
    assert bt.brier([0.5] * 4, y) == pytest.approx(0.25)
    assert bt.log_loss([0.5, 0.5], [1, 0]) == pytest.approx(math.log(2))
    assert bt.log_loss([1.0], [0]) < 20  # clipped, finite
    assert bt.skill(0.2, 0.25) == pytest.approx(0.2)
    assert bt.skill(0.3, 0.25) == pytest.approx(-0.2)
    hr = bt.hit_rate(p, y)
    assert hr == {"hit_rate": pytest.approx(2 / 3), "n_called": 3, "n_no_call": 1}


def test_reliability_bins():
    p = [0.25, 0.35, 0.45, 0.55, 0.65, 0.8, 0.72]
    y = [0, 1, 0, 1, 1, 1, 0]
    rel = bt.reliability(p, y)
    assert [r["bin"] for r in rel] == ["0.2-0.3", "0.3-0.4", "0.4-0.5", "0.5-0.6", "0.6-0.7", "0.7-0.8"]
    assert [r["n"] for r in rel] == [1, 1, 1, 1, 1, 2]  # 0.8 falls in the last bin
    assert rel[-1]["observed_rate"] == 0.5 and rel[-1]["mean_p"] == pytest.approx(0.76)


def test_bootstrap_and_baselines():
    rng = np.random.default_rng(3)
    n = 240
    y = rng.integers(0, 2, n)
    dates = np.repeat([f"d{k}" for k in range(20)], 12)
    same = bt.bootstrap_diff(np.full(n, 0.5), np.full(n, 0.5), y, dates, n_boot=200)
    assert same["diff"] == 0 and same["ci95"] == [0, 0] and same["clusters"] == 20
    perfect = bt.bootstrap_diff(y.astype(float), np.full(n, 0.5), y, dates, n_boot=200)
    assert perfect["diff"] == pytest.approx(-0.25) and perfect["ci95"][1] < 0
    df = pd.DataFrame(
        {
            "date": dates,
            "ticker": np.tile([f"T{k}" for k in range(12)], 20),
            "p": np.where(y == 1, 0.6, 0.4),
            "base_rate": 0.5,
            "beat": y,
        }
    )
    s = bt.summarize(df, n_boot=200)
    assert s["scores"]["always_0.5"]["brier"] == 0.25 and s["scores"]["always_0.5"]["bss_vs_0.5"] == 0
    assert s["scores"]["ticker_base_rate"]["brier"] == 0.25
    assert s["scores"]["engine_price_only"]["brier"] == pytest.approx(0.16)
    assert s["scores"]["engine_price_only"]["bss_vs_0.5"] == pytest.approx(0.36)
    assert s["scores"]["engine_price_only"]["hit_rate"] == 1.0
    assert s["brier_diff_engine_minus_0.5"]["diff"] == pytest.approx(-0.09)


def test_output_schema_is_json_safe(synth):
    close, volume = synth
    df = bt.add_hist_rate(bt.walk_forward(close, volume, tickers=TICKERS, min_history=524, step=20), close)
    s = bt.summarize(df, n_boot=100)
    for key in (
        "n_forecasts",
        "n_dates",
        "observed_beat_rate",
        "scores",
        "reliability",
        "per_ticker",
        "brier_diff_engine_minus_0.5",
        "brier_diff_engine_minus_base_rate",
    ):
        assert key in s
    assert {"engine_price_only", "always_0.5", "ticker_base_rate", "ticker_raw_hist_rate"} <= set(s["scores"])
    for v in s["scores"].values():
        assert {"brier", "bss_vs_0.5", "log_loss", "hit_rate"} <= set(v)
    assert set(s["brier_diff_engine_minus_0.5"]) >= {"diff", "ci95", "p_engine_worse"}
    assert ((df["p"] >= 0.2) & (df["p"] <= 0.8)).all()
    json.dumps(bt.clean(s), allow_nan=False)
