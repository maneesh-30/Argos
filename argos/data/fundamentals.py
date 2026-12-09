"""Company fundamentals from Yahoo Finance key statistics (via yfinance), as citable documents.

Each stock gets one short document of plain sentences ("HDFC Bank's quarterly profit grew 21.3% year on year.")
so the quarantined reader, the debaters and the fact-checker treat fundamentals exactly like any other
evidence: quoted verbatim, cited by passage id, numbers checked against the source.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..models import Document, now_iso, sha256
from .universe import UNIVERSE, name_of

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "snapshots" / "fundamentals.json"
SOURCE = "Yahoo Finance key statistics"
FIELDS = [
    "trailingPE",
    "priceToBook",
    "returnOnEquity",
    "profitMargins",
    "revenueGrowth",
    "earningsGrowth",
    "dividendYield",
]
FLAT_GROWTH = 0.0005  # below 0.05% either way, growth is reported as flat rather than "grew 0.0%"
FETCH_WORKERS = 6

Stats = dict[str, Any]


def _pct(x: float) -> str:
    """Unsigned percent with one decimal; the verb carries the sign."""
    return f"{abs(x) * 100:.1f}%"


def _growth_sentence(what: str) -> Callable[[str, float], str]:
    """Sentence builder for a year-on-year growth figure ("profit", "revenue")."""

    def sentence(n: str, g: float) -> str:
        if abs(g) < FLAT_GROWTH:
            return f"{n}'s quarterly {what} was flat year on year."
        return f"{n}'s quarterly {what} {'grew' if g > 0 else 'fell'} {_pct(g)} year on year."

    return sentence


def _margin(n: str, v: float) -> str:
    return f"{n}'s net profit margin is {_pct(v)}."


def _roe(n: str, v: float) -> str:
    return f"{n}'s return on equity is {_pct(v)}."


def _pe(n: str, v: float) -> str:
    return f"{n} trades at {v:.1f} times its trailing earnings."


def _pb(n: str, v: float) -> str:
    return f"{n} trades at {v:.1f} times its book value."


# Statistic -> sentence, in the order the sentences appear. dividendYield is fetched but not described.
SENTENCES: list[tuple[str, Callable[[str, float], str]]] = [
    ("earningsGrowth", _growth_sentence("profit")),
    ("revenueGrowth", _growth_sentence("revenue")),
    ("profitMargins", _margin),
    ("returnOnEquity", _roe),
    ("trailingPE", _pe),
    ("priceToBook", _pb),
]


def describe(ticker: str, s: Stats) -> str:
    """Turn raw statistics into short factual sentences (no opinions)."""
    n = name_of(ticker)
    return " ".join(sentence(n, s[key]) for key, sentence in SENTENCES if s.get(key) is not None)


def to_documents(stats: dict[str, Stats], fetched_at: str | None = None) -> list[Document]:
    """One citable market-data document per stock with any describable statistic."""
    docs = []
    for t, s in stats.items():
        text = describe(t, s)
        if not text:
            continue
        docs.append(
            Document(
                id="fund-" + sha256(t + text)[:8],
                title=f"{name_of(t)}: key statistics",
                text=text,
                source=SOURCE,
                source_type="market_data",
                url=f"https://finance.yahoo.com/quote/{t}/key-statistics",
                fetched_at=fetched_at or now_iso(),
                ticker=t,
            )
        )
    return docs


def fetch_stats(tickers: list[str]) -> dict[str, Stats]:
    """Numeric key statistics per ticker, fetched in parallel; tickers that fail or return nothing are dropped."""
    from concurrent.futures import ThreadPoolExecutor

    import yfinance as yf

    def one(t: str) -> tuple[str, Stats]:
        """Statistics for one ticker, or {} on any failure."""
        try:
            info = yf.Ticker(t).info or {}
            return t, {k: info.get(k) for k in FIELDS if isinstance(info.get(k), (int, float))}
        except Exception as exc:
            log.warning("fundamentals failed for %s: %s", t, exc)
            return t, {}

    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        return {t: s for t, s in pool.map(one, tickers) if s}


def save_snapshot(stats: dict[str, Stats]) -> None:
    """Commit the raw statistics so the offline demo has fundamentals."""
    SNAPSHOT.write_text(json.dumps({"fetched_at": now_iso(), "stats": stats}, indent=1), encoding="utf-8")


def load_snapshot() -> list[Document]:
    """Documents from the committed snapshot ([] if there is none)."""
    if not SNAPSHOT.exists():
        return []
    data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return to_documents(data["stats"], data.get("fetched_at"))


def fetch_fundamentals(tickers: list[str] | None = None) -> tuple[list[Document], str]:
    """Live key statistics, falling back to the committed snapshot."""
    tickers = tickers or list(UNIVERSE)
    try:
        stats = fetch_stats(tickers)
        if not stats:
            raise RuntimeError("no fundamentals returned")
        return to_documents(stats), "Yahoo Finance key statistics (live)"
    except Exception as exc:
        log.warning("Live fundamentals unavailable (%s); using snapshot", exc)
        return load_snapshot(), "Yahoo Finance key statistics snapshot (offline fallback)"
