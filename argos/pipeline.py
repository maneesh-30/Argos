"""Runs the whole desk: Mailroom -> Security Gate -> Reader -> Calculator -> Debate ->
Fact-Checker -> Confidence Engine -> Judge -> Risk Manager -> Teacher."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from . import DISCLAIMER, __version__
from .agents.debate import debate, rebuttals, red_team
from .agents.judge import invalidation, judge
from .citations import CitationReport, check_arguments
from .data.market import Metrics, compute_metrics
from .data.universe import UNIVERSE, name_of
from .evidence import EvidenceStore
from .explain import hindi_mode, riya_mode, speech_text
from .guard import gate
from .guard.corroborate import live_search
from .guardrails import enforce
from .llm import LLM
from .models import Argument, Document, Fact, Forecast, GateVerdict, now_iso, sha256
from .portfolio import LIMITS, Portfolio, build
from .reader import read
from .scoring import company_facts, contributions, disagreement, label, macro_rate_facts, probability

ROOT = Path(__file__).resolve().parents[1]
HORIZON_DAYS = 20  # 4 trading weeks: the horizon every forecast is made for
FEED_TITLE_CHARS = 90
ALERT_TITLE_CHARS = 80
FEED_ID_HASH_CHARS = 8
RUN_ID_HASH_CHARS = 10
COST_DECIMALS = 3
RATIO_DECIMALS = 3
SECONDS_DECIMALS = 2


@dataclass
class StockReport:
    """Everything the desk produced for one stock: forecast, evidence, debate and explanations."""

    forecast: Forecast
    metrics: Metrics
    facts: list[Fact]
    arguments: list[Argument]
    red_team: Argument
    citations: CitationReport
    riya: str
    hindi: str
    speech: str
    thesis_author: str


@dataclass
class DeskRun:
    """One full desk run across the universe, with its provenance and LLM usage."""

    run_id: str
    created_at: str
    data_sources: list[str]
    provider: str
    models: dict[str, str]
    focus: str
    reports: dict[str, StockReport]
    verdicts: dict[str, GateVerdict]
    store: EvidenceStore
    portfolio: Portfolio
    usage: dict[str, Any]  # counters plus the per-call trace list
    seconds: float
    alerts: list[str] = field(default_factory=list)


def make_feed_item(
    text: str, source: str, source_type: str, ticker: str | None, title: str = "", url: str = ""
) -> Document:
    """A feed item added by a user/judge in the app (Market Shock)."""
    title = title or text[:FEED_TITLE_CHARS]
    return Document(
        id="user-" + sha256(text + source + now_iso())[:FEED_ID_HASH_CHARS],
        title=title,
        text=text,
        source=source or "User-added",
        source_type=source_type,
        url=url,
        ticker=ticker,
        user_added=True,
    )


def _merge_reports(into: CitationReport, other: CitationReport) -> None:
    """Add another fact-check tally into an existing one."""
    into.checked += other.checked
    into.passed += other.passed
    into.dropped += other.dropped


def _checked_debate(
    ticker: str, cf: list[Fact], rf: list[Fact], m: Metrics, llm: LLM
) -> tuple[list[Argument], CitationReport]:
    """Both debate rounds, each passed through the fact-checker."""
    args, cite_rep = check_arguments(debate(ticker, cf, rf, m, llm), cf + rf, m)
    # Round 2: each side rebuts the other's VERIFIED case; the fact-checker checks the rebuttals too.
    reb, reb_rep = check_arguments(rebuttals(args, cf + rf, m, llm), cf + rf, m)
    _merge_reports(cite_rep, reb_rep)
    return args + reb, cite_rep


def analyse_stock(
    ticker: str,
    m: Metrics,
    facts_all: list[Fact],
    store: EvidenceStore,
    verdicts: dict[str, GateVerdict],
    llm: LLM,
) -> StockReport:
    """Debate, score, judge and explain one stock."""
    cf = company_facts(ticker, facts_all, store)
    rf = macro_rate_facts(facts_all)
    args, cite_rep = _checked_debate(ticker, cf, rf, m, llm)
    contribs = contributions(ticker, m, facts_all, store)
    p, steps = probability(m.values["base_rate"], contribs, m.values["vol_ann"])
    direction, conf = label(p)
    rt = red_team(store, verdicts, ticker)
    kept_out = len(rt.points)
    thesis, pre, author = judge(ticker, p, direction, conf, steps, args, m, kept_out, llm)
    thesis, _ = enforce(thesis)
    fc = Forecast(
        ticker=ticker,
        name=name_of(ticker),
        horizon_days=HORIZON_DAYS,
        probability=p,
        base_rate=round(m.values["base_rate"], RATIO_DECIMALS),
        contributions=steps,
        direction=direction,
        confidence_label=conf,
        thesis=thesis,
        premortem=pre,
        invalidation=invalidation(direction, m),
        disagreement=disagreement(contribs),
    )
    return StockReport(
        fc,
        m,
        cf + rf,
        args,
        rt,
        cite_rep,
        riya_mode(fc, kept_out),
        hindi_mode(fc, kept_out),
        speech_text(fc),
        author,
    )


def _strip_passages(docs: list[Document]) -> list[Document]:
    """Fresh copies without passages, so every run re-chunks from the raw text."""
    return [Document(**{k: v for k, v in asdict(d).items() if k != "passages"}) for d in docs]


def _user_alerts(store: EvidenceStore, verdicts: dict[str, GateVerdict]) -> list[str]:
    """Tell the user when something they added was not accepted by the security gate."""
    alerts = []
    for did, v in verdicts.items():
        d = store.docs[did]
        if d.user_added and v.status != "accepted":
            alerts.append(f"{v.status.upper()}: {d.title[:ALERT_TITLE_CHARS]} - {' '.join(v.reasons)}")
    return alerts


def _usage(llm: LLM) -> dict[str, Any]:
    """LLM call counters plus the per-call trace, for the cost panel and exports."""
    u = llm.usage
    return {
        "llm_calls": u.calls,
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "cost_inr": round(u.cost_inr, COST_DECIMALS),
        "llm_errors": len(u.errors),
        "trace": list(u.trace),
    }


def _analyse_all(
    metrics: dict[str, Metrics],
    facts: list[Fact],
    store: EvidenceStore,
    verdicts: dict[str, GateVerdict],
    llm: LLM,
    focus: str,
) -> dict[str, StockReport]:
    """Cost-aware routing: only the stock the user is looking at gets LLM debaters and judge."""
    offline = LLM("offline")
    return {
        t: analyse_stock(t, m, facts, store, verdicts, llm if t == focus else offline)
        for t, m in metrics.items()
    }


def run_desk(
    close: pd.DataFrame,
    volume: pd.DataFrame,
    news: list[Document],
    focus: str,
    extra: list[Document] | None = None,
    llm: LLM | None = None,
    sources: list[str] | None = None,
    tickers: list[str] | None = None,
    live_checks: bool = False,
) -> DeskRun:
    """Run every stage for the whole universe; only the focus stock uses the online LLM."""
    t0 = time.time()
    llm = llm or LLM()
    tickers = tickers or list(UNIVERSE)
    docs = _strip_passages(news + (extra or []))
    metrics = {t: compute_metrics(t, close, volume) for t in tickers if t in close}
    # Live corroboration of severe claims only when we are online (keeps offline runs deterministic).
    verdicts = gate.judge(docs, metrics, corroborate=live_search if live_checks else None)
    store = EvidenceStore(docs)
    facts = read(store, verdicts, llm, focus)  # LLM reads the focused stock only; rules read the rest
    reports = _analyse_all(metrics, facts, store, verdicts, llm, focus)
    pf = build(
        {t: r.forecast for t, r in reports.items()},
        close,
        {t: m.values["vol_ann"] for t, m in metrics.items()},
    )
    return DeskRun(
        run_id=sha256(now_iso() + focus)[:RUN_ID_HASH_CHARS],
        created_at=now_iso(),
        data_sources=sources or [],
        provider=llm.provider,
        models=dict(llm.models),
        focus=focus,
        reports=reports,
        verdicts=verdicts,
        store=store,
        portfolio=pf,
        usage=_usage(llm),
        seconds=round(time.time() - t0, SECONDS_DECIMALS),
        alerts=_user_alerts(store, verdicts),
    )


def export(run: DeskRun, out_dir: Path | None = None) -> Path:
    """Write forecasts, portfolio and the full evidence pack (replayable) to JSON."""
    out_dir = out_dir or ROOT / "outputs"
    out_dir.mkdir(exist_ok=True)
    forecasts = [
        {
            "ticker": r.forecast.ticker,
            "name": r.forecast.name,
            "horizon_trading_days": HORIZON_DAYS,
            "p_beat_nifty50": r.forecast.probability,
            "direction": r.forecast.direction,
            "confidence": r.forecast.confidence_label,
            "base_rate": r.forecast.base_rate,
            "contributions_pp": [asdict(c) for c in r.forecast.contributions],
            "thesis": r.forecast.thesis,
            "premortem": r.forecast.premortem,
            "invalidation": r.forecast.invalidation,
            "citation_accuracy": round(r.citations.accuracy, RATIO_DECIMALS),
            "last_price": r.metrics.last_price,
            "as_of": r.metrics.last_date,
        }
        for r in run.reports.values()
    ]
    meta = {
        "run_id": run.run_id,
        "created_at": run.created_at,
        "argos_version": __version__,
        "data_sources": run.data_sources,
        "llm_provider": run.provider,
        "models": run.models,
        "usage": run.usage,
        "seconds": run.seconds,
        "disclaimer": DISCLAIMER,
    }
    (out_dir / "forecasts.json").write_text(
        json.dumps({"meta": meta, "forecasts": forecasts}, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    pf = run.portfolio
    (out_dir / "portfolio.json").write_text(
        json.dumps(
            {
                "meta": meta,
                "weights": pf.weights,
                "cash": pf.cash,
                "limits": LIMITS,
                "risk": pf.risk,
                "stress_tests": pf.stress,
                "notes": pf.notes,
            },
            indent=1,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    evidence = {
        "meta": meta,
        "documents": [
            {**{k: v for k, v in asdict(d).items() if k != "passages"}, "gate": asdict(run.verdicts[d.id])}
            for d in run.store.docs.values()
        ],
        "facts": [asdict(f) for r in run.reports.values() for f in r.facts],
    }
    (out_dir / "evidence_pack.json").write_text(
        json.dumps(evidence, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    return out_dir
