"""Forecast ledger: append, de-duplicate, cap, resolve against prices, and score honestly."""

import json
from pathlib import Path

import pandas as pd
import pytest

from argos import ledger
from argos.data.universe import BENCHMARK
from argos.ledger import HISTORICAL_SOURCE, LedgerEntry


@pytest.fixture
def ledger_file(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    monkeypatch.setenv(ledger.LEDGER_ENV, str(path))
    return path


@pytest.fixture
def close():
    """Stock A beats the Nifty (+10% vs +1%), stock B lags it (-5% vs +1%)."""
    idx = pd.bdate_range("2025-01-01", periods=30)
    n = len(idx)
    nifty = [100.0] * 10 + [101.0] * (n - 10)
    a = [50.0] * 10 + [55.0] * (n - 10)
    b = [200.0] * 10 + [190.0] * (n - 10)
    return pd.DataFrame({BENCHMARK: nifty, "A.NS": a, "B.NS": b}, index=idx)


def _entry(ticker="A.NS", p=0.6, call="outperform", created="2025-01-01", resolves="2025-01-29", price=50.0):
    return LedgerEntry(ticker, p, call, created, price, 100.0, resolves)


def test_path_comes_from_env_and_defaults_outside_repo(monkeypatch, tmp_path):
    monkeypatch.setenv(ledger.LEDGER_ENV, str(tmp_path / "x.json"))
    assert ledger.ledger_path() == tmp_path / "x.json"
    monkeypatch.delenv(ledger.LEDGER_ENV)
    default = ledger.ledger_path()
    assert default.name == ledger.DEFAULT_LEDGER_NAME
    assert Path(ledger.ROOT) not in default.parents


def test_append_then_load_round_trips(ledger_file):
    assert ledger.append([_entry(), _entry("B.NS", 0.4, "underperform", price=200.0)]) == 2
    loaded = ledger.load()
    assert [e.ticker for e in loaded] == ["A.NS", "B.NS"]
    assert loaded[0] == _entry()


def test_same_ticker_day_and_probability_is_stored_once(ledger_file):
    ledger.append([_entry()])
    assert ledger.append([_entry(), _entry(p=0.6000001)]) == 0
    assert ledger.append([_entry(p=0.65)]) == 1
    assert len(ledger.load()) == 2


def test_file_is_capped_keeping_the_newest(ledger_file, monkeypatch):
    monkeypatch.setattr(ledger, "MAX_ENTRIES", 3)
    ledger.append([_entry(created=f"2025-01-0{d}") for d in range(1, 6)])
    kept = ledger.load()
    assert len(kept) == 3 and kept[-1].created == "2025-01-05" and kept[0].created == "2025-01-03"


def test_missing_or_corrupt_file_is_an_empty_ledger(ledger_file):
    assert ledger.load() == []
    ledger_file.write_text("{not json", encoding="utf-8")
    assert ledger.load() == []
    ledger_file.write_text(json.dumps([{"ticker": "A.NS"}, "junk"]), encoding="utf-8")
    assert ledger.load() == []


def test_resolution_date_uses_business_days_or_real_calendar():
    assert ledger.resolution_date("2025-01-03", horizon=1) == "2025-01-06"  # Friday -> Monday
    idx = pd.DatetimeIndex(["2025-01-01", "2025-01-02", "2025-01-06"])
    assert ledger.resolution_date("2025-01-01", idx, horizon=2) == "2025-01-06"


def test_open_entry_says_when_it_resolves(close):
    (s,) = ledger.score([_entry(resolves="2999-01-01")], close)
    assert not s.resolved and s.status == "open, resolves on 2999-01-01"


def test_open_entry_past_its_date_says_prices_are_missing(close):
    (s,) = ledger.score([_entry(resolves="2025-06-02")], close)
    assert s.status.startswith("open, resolves on 2025-06-02") and "prices loaded only up to" in s.status


def test_resolves_hits_and_misses_on_relative_return(close):
    scored = ledger.score(
        [
            _entry("A.NS", 0.6, "outperform"),
            _entry("B.NS", 0.6, "outperform", price=200.0),
            _entry("B.NS", 0.3, "underperform", price=200.0),
        ],
        close,
    )
    assert [s.status for s in scored] == ["hit", "miss", "hit"]
    assert [s.outcome for s in scored] == [1, 0, 0]
    assert scored[0].relative_return == pytest.approx(0.10 - 0.01)


def test_brier_and_hit_rate(close):
    scored = ledger.score(
        [
            _entry("A.NS", 0.6, "outperform"),
            _entry("B.NS", 0.6, "outperform", price=200.0),
            _entry("B.NS", 0.5, "no edge", price=200.0),
            _entry(resolves="2026-01-01"),
        ],
        close,
    )
    s = ledger.summarize(scored)
    assert (s.n_total, s.n_resolved, s.n_directional, s.hits) == (4, 3, 2, 1)
    assert s.hit_rate == pytest.approx(0.5)
    assert s.brier == pytest.approx(((0.6 - 1) ** 2 + 0.6**2 + 0.5**2) / 3)


def test_empty_summary_has_no_scores():
    s = ledger.summarize([])
    assert s.hit_rate is None and s.brier is None


def test_unknown_ticker_is_not_scored(close):
    (s,) = ledger.score([_entry("ZZZ.NS")], close)
    assert s.outcome is None and s.status == ledger.STATUS_NO_DATA


def test_entries_from_run_are_priced_and_deduped(desk_run, prices, ledger_file):
    close, _ = prices
    entries = ledger.entries_from_run(desk_run, close)
    assert len(entries) == len(desk_run.reports)
    e = entries[0]
    assert e.run_id == desk_run.run_id and e.nifty > 0 and e.resolves > e.created
    assert ledger.append(entries) == len(entries)
    assert ledger.append(ledger.entries_from_run(desk_run, close)) == 0


def test_seed_is_labelled_historical_and_matches_backtest_outcomes(prices):
    close, _ = prices
    seeded = ledger.seed_from_backtest(close)
    assert seeded and all(e.source == HISTORICAL_SOURCE for e in seeded)
    df = pd.read_csv(ledger.BACKTEST_CSV)
    scored = ledger.score(seeded, close)
    assert [s.outcome for s in scored] == df["beat"].astype(int).tolist()


def test_seed_from_missing_csv_is_empty(prices, tmp_path):
    close, _ = prices
    assert ledger.seed_from_backtest(close, tmp_path / "nope.csv") == []
