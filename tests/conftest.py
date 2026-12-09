import os

# Tests are offline and deterministic: never use a developer's .env key or spend API quota.
os.environ["ARGOS_LLM_PROVIDER"] = "offline"

import pandas as pd
import pytest

from argos.data import fundamentals, market, news
from argos.data.market import compute_metrics


@pytest.fixture(scope="session")
def prices():
    close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
    return close, volume


@pytest.fixture(scope="session")
def snapshot_news():
    return news.load_snapshot() + fundamentals.load_snapshot()


@pytest.fixture(scope="session")
def metrics(prices):
    close, volume = prices
    return {t: compute_metrics(t, close, volume) for t in ["HDFCBANK.NS", "INFY.NS", "DLF.NS", "TCS.NS"]}


@pytest.fixture(scope="session")
def desk_run(prices, snapshot_news):
    from argos.pipeline import run_desk
    close, volume = prices
    return run_desk(close, volume, snapshot_news, "HDFCBANK.NS")
