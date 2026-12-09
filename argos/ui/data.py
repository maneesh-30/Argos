"""Cached market and news loaders; the cache keeps the live feeds from being hit on every Streamlit rerun."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd
import streamlit as st

from argos.data import fundamentals, market, news, official
from argos.data.universe import UNIVERSE
from argos.models import Document

DATA_ENV_VAR = "ARGOS_DATA"
LIVE_MODE, SNAPSHOT_MODE = "live", "snapshot"
CACHE_TTL_SECONDS = 1800  # 30 minutes: fresh enough for a 4-week forecast, light on yfinance / Google News
PRICES_SPINNER = "Fetching live NSE prices (yfinance)…"
NEWS_SPINNER = "Fetching live news (Google News RSS)…"


@dataclass
class DeskData:
    """Everything the desk reads, plus where it came from, so the page can always cite its sources."""

    close: pd.DataFrame
    volume: pd.DataFrame
    price_src: str
    news_docs: list[Document]
    news_src: str


def data_mode() -> str:
    """Read on every rerun so ``ARGOS_DATA=snapshot`` (tests, offline demos) takes effect without a restart."""
    return os.getenv(DATA_ENV_VAR, LIVE_MODE).strip().lower()


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=PRICES_SPINNER)
def load_prices(mode: str) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Close and volume tables plus a source line; snapshot mode never touches the network."""
    if mode == SNAPSHOT_MODE:
        close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
        volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
        return close, volume, f"yfinance snapshot (ARGOS_DATA=snapshot, last bar {close.index[-1].date()})"
    return market.fetch_prices()


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=NEWS_SPINNER)
def load_news(mode: str) -> tuple[list[dict[str, Any]], str]:
    """News, fundamentals and official RSS as plain dicts, because st.cache_data must be able to pickle them."""
    if mode == SNAPSHOT_MODE:
        docs = (
            news.load_snapshot(list(UNIVERSE))
            + fundamentals.load_snapshot()
            + official.load_snapshot(list(UNIVERSE))
        )
        return [asdict(d) for d in docs], "news + fundamentals + official RSS snapshot (ARGOS_DATA=snapshot)"
    docs, src = news.fetch_news(list(UNIVERSE))
    fund, fsrc = fundamentals.fetch_fundamentals(list(UNIVERSE))
    off, osrc = official.fetch_official(list(UNIVERSE))
    return [asdict(d) for d in docs + fund + off], f"{src} · {fsrc} · {osrc}"


def clear_caches() -> None:
    """Force the next load to fetch again (the sidebar's Refresh button)."""
    load_prices.clear()
    load_news.clear()


def to_document(row: dict[str, Any]) -> Document:
    """Rebuild a Document from its dict; passages are dropped because the pipeline re-chunks every document."""
    return Document(**{k: v for k, v in row.items() if k != "passages"})


def load_desk_data() -> DeskData:
    """Load prices and news for the current data mode."""
    mode = data_mode()
    close, volume, price_src = load_prices(mode)
    news_rows, news_src = load_news(mode)
    return DeskData(close, volume, price_src, [to_document(r) for r in news_rows], news_src)
