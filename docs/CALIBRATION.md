# Calibration backtest (walk-forward, price-only)

Reproduce: `.venv/Scripts/python scripts/backtest.py` (uses the committed price snapshot, so it is deterministic;
`--live` refetches prices). Outputs: `reports/calibration.json` (all numbers), `reports/backtest_forecasts.csv`
(one row per forecast) and `reports/reliability.html` (reliability diagram). Code: `argos/backtest.py`;
tests: `tests/test_backtest.py`.

## What is tested, and what is not

The live forecast is: the stock's shrunk 2-year base rate, plus bounded contributions (3-month momentum, 1-month
reversal, company news, fundamentals, interest-rate facts), then a humility shrink toward 50% and a hard cap at
20%/80% (`argos/scoring.py`).

**News, fundamentals and rate facts cannot be backtested**: we do not have point-in-time historical news, and
re-reading today's news against old prices would leak the future. So this backtest scores only the price-derived
part of the engine: `contributions(ticker, metrics, facts=[])` followed by the real `probability()`. The scoring
code is called unchanged; `argos/backtest.py` only wraps it. The result says nothing about whether the news
layer helps or hurts.

## Method

- Universe: the 12 stocks in `argos/data/universe.py`; benchmark `^NSEI` (Nifty 50). Prices: `snapshots/prices.csv`
  (Dec 2019 to Dec 2026, adjusted closes).
- Rebalance every 20 trading days, starting once 524 rows of history exist (2-year base-rate lookback plus one
  horizon), so the first forecast is 2022-01-14 and the last 2026-10-27: 60 dates x 12 stocks = 720 forecasts.
- At each date the real `compute_metrics` gets `close.iloc[:i+1]` and `volume.iloc[:i+1]` only. The outcome is
  "stock 20-day return > Nifty 20-day return" over rows i to i+20. With step = horizon, each stock's outcome
  windows do not overlap.
- No look-ahead is tested: multiplying every price after a cut-off by random factors (and volumes by 50) leaves
  all earlier forecasts and base rates bit-for-bit identical; the walk-forward table is unchanged when prices after
  the last outcome window change.
- Baselines: always 50%; the per-ticker base rate (the engine's own shrunk prior, i.e. the engine with no
  contributions and no shrink); and a raw expanding historical beat rate using only completed windows.
- Confidence interval: bootstrap of the Brier difference, resampling whole rebalance dates (5,000 draws), because
  12 stocks on one date share a market move and are not independent.

## Results (snapshot, 720 forecasts, observed beat rate 49.2%)

| Forecast | Brier | Skill vs 50% | Log loss | Direction hit rate |
|---|---|---|---|---|
| **Engine, price-only** | **0.2538** | **-1.5%** | 0.7009 | 47.1% (711 calls) |
| Always 50% | 0.2500 | 0 | 0.6931 | n/a |
| Per-ticker base rate (engine prior) | 0.2534 | -1.3% | 0.6999 | 47.8% |
| Raw expanding historical rate | 0.2545 | -1.8% | 0.7022 | 50.3% |

- Engine minus 50% baseline: **+0.0038 Brier (worse), 95% CI [+0.0000, +0.0076]**; 98% of bootstrap draws have the
  engine worse.
- Engine minus base-rate baseline: +0.0005, 95% CI [-0.0006, +0.0017] (no detectable difference).
- Brier skill score vs the base-rate baseline: -0.2%.
- The forecasts are very cautious: range 36%-63%, mean distance from 50% only 3.5 points.

Reliability (forecast bin, count, mean forecast, observed share that beat the Nifty):

| Bin | n | Mean forecast | Observed |
|---|---|---|---|
| 0.2-0.3 | 0 | - | - |
| 0.3-0.4 | 15 | 0.387 | 0.600 |
| 0.4-0.5 | 407 | 0.463 | 0.514 |
| 0.5-0.6 | 296 | 0.527 | 0.456 |
| 0.6-0.7 | 2 | 0.620 | 0.500 |
| 0.7-0.8 | 0 | - | - |

The slope is the wrong way: stocks the engine leaned against beat slightly more often than those it leaned towards.

### Which ingredient hurts (diagnostic ablations, same `probability()` code)

| Variant (50% prior unless stated) | Brier | Skill vs 50% |
|---|---|---|
| Momentum + reversal, flat 50% prior | 0.2506 | -0.2% |
| 1-month reversal only | 0.2499 | +0.05% |
| 3-month momentum only | 0.2509 | -0.3% |

Most of the loss comes from the per-ticker base-rate prior: over 2022-2026 in this universe, relative performance
mean-reverted, so a stock that beat the Nifty over the previous two years was, if anything, slightly less likely to
beat it next month (correlation of base rate with the next 20-day relative return: -0.05). The 3-month momentum term
also had the wrong sign in this period; the 1-month reversal term had the right sign but is tiny. None of these
effects is distinguishable from noise individually.

Sensitivity: rebalancing every 5 days (2,856 overlapping forecasts, 238 dates) gives the same picture: engine 0.2534
vs 0.2500 for 50%. Its CI is narrower but overstated, because overlapping windows on adjacent dates are correlated
and the date-level bootstrap does not account for that.

## Honest reading

On price data alone, the engine has **no forecasting skill**, and it is slightly but measurably worse than saying
50% every time (CI just excludes zero). It is not badly miscalibrated in absolute terms (all forecasts stay near 50%
and the caps and humility shrink do their job), but the small leans it does make come from a historical prior that
did not predict the future here. What follows for the live system:

1. The base-rate prior should be shrunk much harder toward 50%, or dropped; the backtest gives no support for it.
2. The 50% line is a strong baseline for 20-day relative returns. Any claimed edge must come from the news and
   fundamentals layer, which this backtest cannot evaluate. The right check for that is a forward
   (paper-trading) log of live forecasts.

## Limitations

- **No historical news**: only the price-derived part of the forecast is tested (see above).
- **Survivorship**: a fixed universe of 12 of today's large caps, picked with hindsight. Their base rates and
  relative returns are not a random sample.
- **Overlapping windows**: per-ticker outcome windows do not overlap at step 20, but the 2-year base-rate input is
  built from overlapping 20-day windows (about 25 independent ones), and the 12 stocks on the same date are
  correlated. The date-clustered bootstrap handles the second point; the first makes the base rate noisier than its
  sample size suggests.
- **Small sample**: 60 independent dates over about five years, mostly one market regime. A Brier difference of
  about 0.003 is at the edge of what this sample can detect; results could flip in another period.
- Benchmark mismatch: stock prices are dividend-adjusted (yfinance `auto_adjust=True`) but `^NSEI` is a price index,
  so stocks get a small dividend tailwind (roughly 0.1-0.2 percentage points per 20 days) in the outcome. The live
  forecast is scored the same way, so this is consistent, but it is not a total-return comparison.
