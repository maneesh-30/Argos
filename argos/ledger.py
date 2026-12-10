"""Forecast ledger: every run's calls are written down, then marked right or wrong once their window ends.

A forecast says "P(stock beats the Nifty 50 over the next 20 trading days)". The ledger stores the call with
the stock price and Nifty level it was made at, and resolves it after ``HORIZON_DAYS`` business days
(weekdays; Indian market holidays are not modelled, so a live call may resolve a day or two early; back-filled
calls use the real trading calendar from the price history). Scoring is
honest by construction: hit rate counts only directional calls, the Brier score counts every resolved call.

The file lives outside the repository (system temp dir by default, or ``$ARGOS_LEDGER``), so a read-only
container image is fine and nothing personal is ever committed.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import pandas as pd

from .data.universe import BENCHMARK, name_of
from .pipeline import HORIZON_DAYS, ROOT, DeskRun
from .scoring import label

LEDGER_ENV = "ARGOS_LEDGER"
DEFAULT_LEDGER_NAME = "argos_forecast_ledger.json"
MAX_ENTRIES = 5000  # oldest calls are dropped beyond this, so the file stays small (~1 MB)
PROB_DECIMALS = 3  # probabilities equal to this many decimals count as the same call
BACKTEST_CSV = ROOT / "reports" / "backtest_forecasts.csv"
BACKTEST_COLUMNS = {"date", "ticker", "p"}
LIVE_SOURCE = "live run"
HISTORICAL_SOURCE = "historical replay (backtest)"
OUTPERFORM, UNDERPERFORM = "outperform", "underperform"
STATUS_HIT, STATUS_MISS = "hit", "miss"
STATUS_NO_DATA = "unresolved: no price data for the window"
JSON_INDENT = 1


@dataclass(frozen=True)
class LedgerEntry:
    """One recorded call: what was forecast, from which prices, and when it can be checked."""

    ticker: str
    probability: float  # P(beat Nifty 50 over the horizon)
    call: str  # outperform | underperform | no edge
    created: str  # ISO date of the prices the forecast used
    last_price: float  # stock close on ``created``
    nifty: float  # Nifty 50 level on ``created``
    resolves: str  # ISO date after which the call can be scored
    source: str = LIVE_SOURCE
    run_id: str = ""

    def key(self) -> tuple[str, str, float]:
        """Identity for de-duplication: same stock, same day, same probability is the same call."""
        return self.ticker, self.created, round(self.probability, PROB_DECIMALS)


@dataclass(frozen=True)
class ScoredEntry:
    """A ledger entry with its outcome, when the window has ended."""

    entry: LedgerEntry
    status: str  # "hit", "miss", "open, resolves on ..." or a no-data note
    outcome: int | None = None  # 1 = beat the Nifty, 0 = did not, None = not resolved
    relative_return: float | None = None  # stock return minus Nifty return over the window

    @property
    def resolved(self) -> bool:
        """True once the outcome is known."""
        return self.outcome is not None

    def row(self) -> dict[str, Any]:
        """Flat display row (plain values; the UI renders it as a table, never as Markdown)."""
        e = self.entry
        rel = "" if self.relative_return is None else f"{self.relative_return:+.1%}"
        return {
            "Stock": name_of(e.ticker),
            "Made on": e.created,
            "P(beat Nifty)": f"{e.probability:.0%}",
            "Call": e.call,
            "Resolves on": e.resolves,
            "Stock minus Nifty": rel,
            "Result": self.status,
            "Source": e.source,
        }


@dataclass(frozen=True)
class LedgerSummary:
    """Headline numbers over resolved calls."""

    n_total: int
    n_resolved: int
    n_directional: int  # resolved calls that were outperform/underperform
    hits: int
    brier: float | None  # mean squared error of the probability; 0.25 is a coin flip

    @property
    def hit_rate(self) -> float | None:
        """Share of directional resolved calls that were right, or None if there are none yet."""
        return self.hits / self.n_directional if self.n_directional else None


def ledger_path() -> Path:
    """Where the ledger lives: ``$ARGOS_LEDGER`` if set, else a file in the system temp dir."""
    env = os.environ.get(LEDGER_ENV, "").strip()
    return Path(env) if env else Path(tempfile.gettempdir()) / DEFAULT_LEDGER_NAME


def resolution_date(created: str, index: pd.Index | None = None, horizon: int = HORIZON_DAYS) -> str:
    """The date a call made on ``created`` can be scored: ``horizon`` trading days later.

    When the price history already reaches that far (back-filled calls), the real trading calendar in
    ``index`` is used; otherwise the date is approximated with business days (weekdays).
    """
    start = pd.Timestamp(created)
    if index is not None and len(index):
        pos = int(index.searchsorted(start)) + horizon
        if pos < len(index):
            return pd.Timestamp(index[pos]).date().isoformat()
    return (start + pd.offsets.BDay(horizon)).date().isoformat()


def _entry_from_dict(d: dict[str, Any]) -> LedgerEntry | None:
    """Rebuild an entry from JSON, or None when the record is malformed (a corrupt line never crashes the app)."""
    names = {f.name for f in fields(LedgerEntry)}
    try:
        return LedgerEntry(**{k: v for k, v in d.items() if k in names})
    except TypeError:
        return None


def load(path: Path | None = None) -> list[LedgerEntry]:
    """All stored entries; a missing or unreadable file is an empty ledger."""
    path = path or ledger_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    entries = (_entry_from_dict(d) for d in data if isinstance(d, dict))
    return [e for e in entries if e is not None]


def save(entries: list[LedgerEntry], path: Path | None = None) -> None:
    """Write the newest ``MAX_ENTRIES`` entries atomically (temp file, then rename)."""
    path = path or ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = entries[-MAX_ENTRIES:]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps([asdict(e) for e in kept], indent=JSON_INDENT), encoding="utf-8")
    tmp.replace(path)


def append(new: list[LedgerEntry], path: Path | None = None) -> int:
    """Add entries that are not already recorded; returns how many were added."""
    path = path or ledger_path()
    entries = load(path)
    seen = {e.key() for e in entries}
    added = 0
    for e in new:
        if e.key() not in seen:
            entries.append(e)
            seen.add(e.key())
            added += 1
    if added:
        save(entries, path)
    return added


def _level_on(close: pd.DataFrame, column: str, day: str) -> float | None:
    """Last close of ``column`` on or before ``day``, or None when there is none."""
    if column not in close or close.empty:
        return None
    v = close[column].asof(pd.Timestamp(day))  # binary search; skips missing values
    return float(v) if isinstance(v, int | float) and not pd.isna(v) else None


def entries_from_run(run: DeskRun, close: pd.DataFrame) -> list[LedgerEntry]:
    """One entry per stock forecast in a desk run, priced at the date its market data ends."""
    out: list[LedgerEntry] = []
    for t, r in run.reports.items():
        day = r.metrics.last_date
        nifty = _level_on(close, BENCHMARK, day)
        if nifty is None:
            continue
        out.append(
            LedgerEntry(
                ticker=t,
                probability=r.forecast.probability,
                call=r.forecast.direction,
                created=day,
                last_price=r.metrics.last_price,
                nifty=nifty,
                resolves=resolution_date(day),
                source=LIVE_SOURCE,
                run_id=run.run_id,
            )
        )
    return out


def _backtest_entry(day: str, ticker: str, p: float, close: pd.DataFrame) -> LedgerEntry | None:
    """A ledger entry for one back-test forecast, priced from the close history (None if unpriced)."""
    price, nifty = _level_on(close, ticker, day), _level_on(close, BENCHMARK, day)
    if price is None or nifty is None:
        return None
    return LedgerEntry(
        ticker=ticker,
        probability=p,
        call=label(p)[0],
        created=day,
        last_price=price,
        nifty=nifty,
        resolves=resolution_date(day, close.index),
        source=HISTORICAL_SOURCE,
    )


def seed_from_backtest(close: pd.DataFrame, csv_path: Path = BACKTEST_CSV) -> list[LedgerEntry]:
    """Back-filled history from the walk-forward back-test, clearly labelled as a historical replay.

    These calls were made by the same scoring rules on past data (no look-ahead), not recorded live; they
    show what the track record looks like until real runs resolve. They are never written to the ledger file.
    """
    try:
        df = pd.read_csv(csv_path)
    except (OSError, ValueError):
        return []
    if not BACKTEST_COLUMNS.issubset(df.columns):
        return []
    rows = zip(df["date"].astype(str), df["ticker"].astype(str), df["p"].astype(float), strict=True)
    entries = (_backtest_entry(day, ticker, p, close) for day, ticker, p in rows)
    return [e for e in entries if e is not None]


def _resolve(e: LedgerEntry, close: pd.DataFrame) -> ScoredEntry:
    """Score one entry if its window has ended inside the price history; otherwise mark it open."""
    last_day = close.index.max()
    if pd.isna(last_day) or pd.Timestamp(e.resolves) > pd.Timestamp(last_day):
        return ScoredEntry(e, _open_status(e.resolves, last_day))
    price, nifty = _level_on(close, e.ticker, e.resolves), _level_on(close, BENCHMARK, e.resolves)
    if price is None or nifty is None or e.last_price <= 0 or e.nifty <= 0:
        return ScoredEntry(e, STATUS_NO_DATA)
    rel = (price / e.last_price - 1) - (nifty / e.nifty - 1)
    outcome = int(rel > 0)
    return ScoredEntry(e, _hit_or_miss(e.call, outcome), outcome, rel)


def _open_status(resolves: str, last_day: object) -> str:
    """'open, resolves on ...', noting when the date has passed but the loaded prices stop earlier."""
    status = f"open, resolves on {resolves}"
    if pd.Timestamp(resolves) <= pd.Timestamp.today().normalize() and not pd.isna(last_day):
        status += f" (prices loaded only up to {pd.Timestamp(str(last_day)).date().isoformat()})"
    return status


def _hit_or_miss(call: str, outcome: int) -> str:
    """'hit' or 'miss' for a directional call; a 'no edge' call is resolved but neither."""
    if call == OUTPERFORM:
        return STATUS_HIT if outcome else STATUS_MISS
    if call == UNDERPERFORM:
        return STATUS_MISS if outcome else STATUS_HIT
    return "resolved (no-edge call: Brier only)"


def score(entries: list[LedgerEntry], close: pd.DataFrame) -> list[ScoredEntry]:
    """Resolve every entry whose window has ended, using the stock's return minus the Nifty's."""
    return [_resolve(e, close) for e in entries]


def summarize(scored: list[ScoredEntry]) -> LedgerSummary:
    """Hit rate over directional resolved calls and Brier score over all resolved calls."""
    pairs = [(s.entry.probability, s.outcome) for s in scored if s.outcome is not None]
    statuses = [s.status for s in scored]
    brier = sum((p - o) ** 2 for p, o in pairs) / len(pairs) if pairs else None
    return LedgerSummary(
        n_total=len(scored),
        n_resolved=len(pairs),
        n_directional=statuses.count(STATUS_HIT) + statuses.count(STATUS_MISS),
        hits=statuses.count(STATUS_HIT),
        brier=brier,
    )
