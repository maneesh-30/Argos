"""Company fundamentals from Yahoo Finance key statistics (via yfinance), as citable documents.

Each stock gets one short document of plain sentences ("HDFC Bank's quarterly profit grew 21.3% year on year.")
so the quarantined reader, the debaters and the fact-checker treat fundamentals exactly like any other
evidence: quoted verbatim, cited by passage id, numbers checked against the source.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from ..models import Document, now_iso, sha256
from .universe import UNIVERSE, name_of

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "snapshots" / "fundamentals.json"
SOURCE = "Yahoo Finance key statistics"
FIELDS = ["trailingPE", "priceToBook", "returnOnEquity", "profitMargins", "revenueGrowth", "earningsGrowth",
          "dividendYield"]


def _pct(x: float) -> str:
    return f"{abs(x) * 100:.1f}%"


def describe(ticker: str, s: dict) -> str:
    """Turn raw statistics into short factual sentences (no opinions)."""
    n, out = name_of(ticker), []
    if s.get("earningsGrowth") is not None:
        g = s["earningsGrowth"]
        out.append(f"{n}'s quarterly profit was flat year on year." if abs(g) < 0.0005 else
                   f"{n}'s quarterly profit {'grew' if g > 0 else 'fell'} {_pct(g)} year on year.")
    if s.get("revenueGrowth") is not None:
        g = s["revenueGrowth"]
        out.append(f"{n}'s quarterly revenue was flat year on year." if abs(g) < 0.0005 else
                   f"{n}'s quarterly revenue {'grew' if g > 0 else 'fell'} {_pct(g)} year on year.")
    if s.get("profitMargins") is not None:
        out.append(f"{n}'s net profit margin is {_pct(s['profitMargins'])}.")
    if s.get("returnOnEquity") is not None:
        out.append(f"{n}'s return on equity is {_pct(s['returnOnEquity'])}.")
    if s.get("trailingPE") is not None:
        out.append(f"{n} trades at {s['trailingPE']:.1f} times its trailing earnings.")
    if s.get("priceToBook") is not None:
        out.append(f"{n} trades at {s['priceToBook']:.1f} times its book value.")
    return " ".join(out)


def to_documents(stats: dict[str, dict], fetched_at: str | None = None) -> list[Document]:
    docs = []
    for t, s in stats.items():
        text = describe(t, s)
        if not text:
            continue
        docs.append(Document(
            id="fund-" + sha256(t + text)[:8], title=f"{name_of(t)}: key statistics", text=text,
            source=SOURCE, source_type="market_data",
            url=f"https://finance.yahoo.com/quote/{t}/key-statistics", fetched_at=fetched_at or now_iso(), ticker=t))
    return docs


def fetch_stats(tickers: list[str]) -> dict[str, dict]:
    from concurrent.futures import ThreadPoolExecutor

    import yfinance as yf

    def one(t: str) -> tuple[str, dict]:
        try:
            info = yf.Ticker(t).info or {}
            return t, {k: info.get(k) for k in FIELDS if isinstance(info.get(k), (int, float))}
        except Exception as exc:
            log.warning("fundamentals failed for %s: %s", t, exc)
            return t, {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        return {t: s for t, s in pool.map(one, tickers) if s}


def save_snapshot(stats: dict[str, dict]) -> None:
    SNAPSHOT.write_text(json.dumps({"fetched_at": now_iso(), "stats": stats}, indent=1), encoding="utf-8")


def load_snapshot() -> list[Document]:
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
