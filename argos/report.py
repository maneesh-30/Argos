"""Downloadable one-page tear sheet for the focus stock, as Markdown (to read) or JSON (to process).

Everything that came from a feed item, a language model or a user (titles, theses, debate points, gate
reasons) is passed through ``escape_md`` before it goes into Markdown, so a hostile headline such as
``[x](javascript:alert(1))`` renders as literal text in any Markdown viewer, never as a link.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from typing import Any

from . import DISCLAIMER, __version__
from .data.universe import name_of
from .models import Argument
from .pipeline import HORIZON_DAYS, DeskRun, StockReport
from .ui_safety import escape_md

TOP_CONTRIBUTIONS = 5  # largest cited factors shown in the tear sheet
POINTS_PER_AGENT = 2  # debate highlights per agent
MAX_KEPT_OUT = 8  # gate items listed under "kept out"
TITLE_CHARS = 120
POINT_CHARS = 300
NOTE_CHARS = 300
REBUTTAL = "rebuttal"
NO_CITE = "scoring rule"
ACCEPTED = "accepted"
JSON_INDENT = 1


def _e(text: object, max_len: int | None = None) -> str:
    """Shorthand: untrusted text as literal, single-line Markdown."""
    return escape_md(text, max_len=max_len)


def _header(run: DeskRun, report: StockReport, focus: str) -> list[str]:
    """Title, provenance and the call itself."""
    fc = report.forecast
    return [
        f"# Argos tear sheet: {_e(name_of(focus))} ({_e(focus)})",
        "",
        f"Run {_e(run.run_id)} · prices as of {_e(report.metrics.last_date)} · created {_e(run.created_at)} · "
        f"engine {_e(run.provider)} · Argos {_e(__version__)}",
        "",
        "## The call",
        "",
        f"- **Chance of beating the Nifty 50 over {HORIZON_DAYS} trading days: {fc.probability:.0%}**",
        f"- Call: {_e(fc.direction)} ({_e(fc.confidence_label)})",
        f"- Starting point (historical base rate): {fc.base_rate:.0%}",
        f"- Last price: ₹{report.metrics.last_price:,.2f}",
    ]


def _plain_words(report: StockReport) -> list[str]:
    """The plain-language explanation, escaped (it may quote LLM text)."""
    text = escape_md(report.riya.replace("**", ""), single_line=False)
    return ["", "## In plain words", "", text]


def _contributions(report: StockReport) -> list[str]:
    """The largest factors in the probability, each with its citations."""
    top = sorted(report.forecast.contributions, key=lambda c: -abs(c.delta))[:TOP_CONTRIBUTIONS]
    lines = ["", "## What moved the probability", ""]
    if not top:
        lines.append("- Nothing moved it: the call is the historical base rate.")
    for c in top:
        cites = ", ".join(c.cites) or NO_CITE
        lines.append(f"- {_e(c.label)}: {c.delta:+.1f} pp (evidence: {_e(cites)})")
    return lines


def _argument_lines(arg: Argument) -> list[str]:
    """An agent's first few fact-checked points with their citations."""
    lines = [f"- **{_e(arg.agent)}** ({_e(arg.stance)})"]
    if not arg.points:
        lines.append("  - No point survived the fact-checker.")
    for pt in arg.points[:POINTS_PER_AGENT]:
        cites = ", ".join(pt.get("cites", [])) or "none"
        lines.append(f"  - {_e(pt.get('text', ''), POINT_CHARS)} (cites: {_e(cites)})")
    return lines


def _debate(report: StockReport) -> list[str]:
    """Opening cases only: the rebuttals are in the app and the JSON."""
    lines = ["", "## Debate highlights", ""]
    for arg in report.arguments:
        if arg.stance != REBUTTAL:
            lines += _argument_lines(arg)
    cr = report.citations
    lines.append(f"- Fact-checker: {cr.passed} of {cr.checked} cited points kept ({cr.accuracy:.0%}).")
    return lines


def _gate_counts(run: DeskRun) -> Counter[str]:
    """How many feed items got each gate status."""
    return Counter(v.status for v in run.verdicts.values())


def _kept_out(run: DeskRun) -> list[dict[str, Any]]:
    """Every feed item the gate did not accept, with its reasons (raw text; callers escape it)."""
    out = []
    for did, v in run.verdicts.items():
        if v.status == ACCEPTED:
            continue
        doc = run.store.doc(did)
        out.append(
            {
                "status": v.status,
                "title": doc.title if doc else did,
                "source": doc.source if doc else "",
                "reasons": list(v.reasons),
            }
        )
    return out


def _gate(run: DeskRun) -> list[str]:
    """Gate summary plus what was kept out and why."""
    counts = _gate_counts(run)
    summary = ", ".join(f"{n} {_e(status)}" for status, n in sorted(counts.items()))
    lines = ["", "## Security gate", "", f"- {len(run.verdicts)} feed items checked: {summary or 'none'}."]
    kept = _kept_out(run)
    if not kept:
        lines.append("- Nothing was kept out.")
    for k in kept[:MAX_KEPT_OUT]:
        lines.append(
            f"- Kept out ({_e(k['status'])}): “{_e(k['title'], TITLE_CHARS)}” from {_e(k['source'])}. "
            f"Why: {_e(' '.join(k['reasons']), NOTE_CHARS)}"
        )
    if len(kept) > MAX_KEPT_OUT:
        lines.append(f"- … and {len(kept) - MAX_KEPT_OUT} more (full list in the JSON download).")
    return lines


def _portfolio(run: DeskRun) -> list[str]:
    """Paper portfolio weights, risk numbers and the Risk Manager's notes."""
    pf = run.portfolio
    lines = ["", "## Paper portfolio and risk", ""]
    for t, w in sorted(pf.weights.items(), key=lambda kv: -kv[1]):
        lines.append(f"- {_e(name_of(t))}: {w:.1%} (₹{w * pf.capital:,.0f})")
    lines.append(f"- Cash: {pf.cash:.1%} (₹{pf.cash * pf.capital:,.0f}) of ₹{pf.capital:,.0f} paper capital")
    if pf.risk:
        r = pf.risk
        lines.append(
            f"- Volatility {r['expected_vol_ann']:.1%} a year · 1-day 95% VaR {r['var95_1d']:.2%} · "
            f"beta {r['beta_vs_nifty']:.2f} · worst 1-year fall {r['max_drawdown_1y_backtest']:.1%}"
        )
    lines += [f"- {_e(n, NOTE_CHARS)}" for n in pf.notes]
    return lines


def to_markdown(run: DeskRun, focus: str) -> str:
    """One-page tear sheet for the focus stock, safe to open in any Markdown viewer."""
    report = run.reports[focus]
    sections = (
        _header(run, report, focus)
        + _plain_words(report)
        + _contributions(report)
        + _debate(report)
        + _gate(run)
        + _portfolio(run)
        + ["", "## Disclaimer", "", escape_md(DISCLAIMER)]
    )
    return "\n".join(sections) + "\n"


def to_dict(run: DeskRun, focus: str) -> dict[str, Any]:
    """The tear sheet's content as plain data (raw strings: JSON consumers do their own escaping)."""
    report = run.reports[focus]
    fc = report.forecast
    pf = run.portfolio
    return {
        "meta": {
            "run_id": run.run_id,
            "created_at": run.created_at,
            "argos_version": __version__,
            "llm_provider": run.provider,
            "as_of": report.metrics.last_date,
        },
        "forecast": {
            "ticker": focus,
            "name": fc.name,
            "horizon_trading_days": HORIZON_DAYS,
            "p_beat_nifty50": fc.probability,
            "direction": fc.direction,
            "confidence": fc.confidence_label,
            "base_rate": fc.base_rate,
            "last_price": report.metrics.last_price,
            "contributions_pp": [asdict(c) for c in fc.contributions],
            "plain_words": report.riya,
            "thesis": fc.thesis,
        },
        "debate": [asdict(a) for a in report.arguments],
        "citation_accuracy": report.citations.accuracy,
        "gate": {"counts": dict(_gate_counts(run)), "kept_out": _kept_out(run)},
        "portfolio": {
            "profile": pf.profile,
            "capital_inr": pf.capital,
            "weights": pf.weights,
            "cash": pf.cash,
            "risk": pf.risk,
            "notes": pf.notes,
        },
        "disclaimer": DISCLAIMER,
    }


def to_json(run: DeskRun, focus: str) -> str:
    """The tear sheet as a JSON document."""
    return json.dumps(to_dict(run, focus), indent=JSON_INDENT, ensure_ascii=False)
