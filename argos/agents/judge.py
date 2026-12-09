"""The Judge: writes the thesis, the pre-mortem and invalidation triggers.

The Judge explains the probability; it does not choose it (see scoring.py).
Any percentage it writes that differs from the engine's number is removed.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..data.market import Metrics, fmt_metric
from ..data.universe import name_of
from ..llm import LLM
from ..models import Argument, Contribution

PCT = re.compile(r"\b\d{1,3}(\.\d+)?\s*%")

TRADING_DAYS_PER_YEAR = 252
HORIZON_DAYS = 20  # 4 trading weeks
INVALIDATION_SIGMAS = 1.5  # price move that would contradict the call
MAX_CITES_SHOWN = 3
MAX_PREMORTEM = 3
MAX_RISK_DRIVERS = 2  # opposing contributions turned into pre-mortem items
JUDGE_MAX_TOKENS = 700
THESIS_MAX_CHARS = 900
PREMORTEM_MAX_CHARS = 200

GENERIC_PREMORTEM = (
    "A market-wide sell-off or rally swamps company-specific news (4 weeks is short).",
    "A material event happens that is not yet in our feed (results, a filing, a regulatory order).",
)
JUDGE_SYSTEM = (
    "You are the Judge of an equity research desk. You receive a probability computed by a "
    "transparent scoring engine, its contributions, and the debaters' cited points. Write a "
    "thesis of at most 90 words explaining the call, citing ids in square brackets like [F2] or "
    "[M:rel_60d]. Use the given probability exactly; never state any other probability. Then a "
    "pre-mortem: 3 short ways this call could be wrong. No advice, no promises, no buy/sell orders. "
    'Return {"thesis": "...", "premortem": ["...", "...", "..."]}.'
)


def _headline(name: str, p: float, direction: str, conf: str) -> str:
    """One-sentence statement of the call, always quoting the engine's probability."""
    if direction == "no edge":
        return f"Argos sees no meaningful edge on {name}: a {p:.0%} chance of beating the Nifty 50 over the next 4 weeks."
    verb = "beat" if direction == "outperform" else "lag"
    chance = p if direction == "outperform" else 1 - p
    return (
        f"Argos has a {conf} that {name} will {verb} the Nifty 50 over the next 4 weeks "
        f"({chance:.0%} chance; {p:.0%} chance of beating it)."
    )


def _cited(c: Contribution) -> str:
    """Contribution label with its first few citations, e.g. 'momentum [M:rel_60d]'."""
    return f"{c.label.lower()} [{', '.join(c.cites[:MAX_CITES_SHOWN])}]"


def _rules(
    ticker: str,
    p: float,
    direction: str,
    conf: str,
    contribs: list[Contribution],
    m: Metrics,
    n_kept_out: int,
) -> tuple[str, list[str]]:
    """Deterministic thesis and pre-mortem built from the scoring waterfall."""
    ups = sorted([c for c in contribs if c.delta > 0], key=lambda c: -c.delta)
    downs = sorted([c for c in contribs if c.delta < 0], key=lambda c: c.delta)
    body = [_headline(name_of(ticker), p, direction, conf)]
    if ups:
        body.append(f"Main support: {_cited(ups[0])}.")
    if downs:
        body.append(f"Main counterweight: {_cited(downs[0])}.")
    body.append(
        f"It started from a historical base rate of {fmt_metric('base_rate', m.values['base_rate'])} [M:base_rate]."
    )
    if n_kept_out:
        body.append(
            f"{n_kept_out} feed item(s) were kept out by the security gate and had no effect on this number."
        )
    risks = downs if direction == "outperform" else ups
    premortem = [
        f"The {c.label.lower()} turns out to matter more than we weighted it."
        for c in risks[:MAX_RISK_DRIVERS]
    ]
    premortem += GENERIC_PREMORTEM
    return " ".join(body), premortem[:MAX_PREMORTEM]


def invalidation(direction: str, m: Metrics, horizon: int = HORIZON_DAYS) -> list[str]:
    """Price levels that would prove the call wrong: a 1.5-sigma move over the horizon."""
    sigma = m.values["vol_ann"] * math.sqrt(horizon / TRADING_DAYS_PER_YEAR)
    px = m.last_price
    down, up = px * (1 - INVALIDATION_SIGMAS * sigma), px * (1 + INVALIDATION_SIGMAS * sigma)
    if direction == "outperform":
        lvl = f"Thesis is wrong if the price closes below ₹{down:,.0f} (a 1.5-sigma 4-week fall from ₹{px:,.0f})."
    elif direction == "underperform":
        lvl = (
            f"Thesis is wrong if the price closes above ₹{up:,.0f} (a 1.5-sigma 4-week rise from ₹{px:,.0f})."
        )
    else:
        lvl = f"A move outside ₹{down:,.0f}-₹{up:,.0f} would show the market found an edge we missed."
    return [lvl, "Re-run immediately if an exchange filing, RBI decision or results announcement arrives."]


def _judge_prompt(
    ticker: str, p: float, direction: str, conf: str, contribs: list[Contribution], args: list[Argument]
) -> str:
    """User message for the LLM Judge: the fixed probability, its waterfall and the debate."""
    return (
        f"Stock {name_of(ticker)}; P(beat Nifty 50 in 4 weeks) = {p:.0%} ({direction}, {conf}).\n"
        "Contributions (pp): "
        + "; ".join(f"{c.label}: {c.delta:+.1f} {c.cites}" for c in contribs)
        + "\nDebate:\n"
        + "\n".join(
            f"{a.agent}: " + " | ".join(f"{pt['text']} {pt.get('cites')}" for pt in a.points) for a in args
        )
    )


def _scrub_percentages(text: str, p: float) -> str:
    """Remove any percentage other than the engine's p or 1-p: the Judge may not invent odds."""
    allowed = {f"{p:.0%}", f"{1 - p:.0%}"}
    return PCT.sub(
        lambda mm: mm.group(0) if mm.group(0).replace(" ", "") in allowed else "[number removed]", text
    )


def _llm_premortem(data: dict[str, Any]) -> list[str] | None:
    """The LLM's pre-mortem items, trimmed; None if it gave none."""
    items = data.get("premortem")
    if isinstance(items, list) and items:
        return [str(x)[:PREMORTEM_MAX_CHARS] for x in items[:MAX_PREMORTEM]]
    return None


def judge(
    ticker: str,
    p: float,
    direction: str,
    conf: str,
    contribs: list[Contribution],
    args: list[Argument],
    m: Metrics,
    n_kept_out: int,
    llm: LLM,
) -> tuple[str, list[str], str]:
    """Return (thesis, pre-mortem, author); the LLM writes prose when online, rules otherwise."""
    thesis, pre = _rules(ticker, p, direction, conf, contribs, m, n_kept_out)
    if not llm.online:
        return thesis, pre, "rules"
    user = _judge_prompt(ticker, p, direction, conf, contribs, args)
    data = llm.complete_json(JUDGE_SYSTEM, user, role="judge", max_tokens=JUDGE_MAX_TOKENS, agent="Judge")
    if not (isinstance(data, dict) and data.get("thesis")):
        return thesis, pre, "rules"
    thesis = _scrub_percentages(str(data["thesis"])[:THESIS_MAX_CHARS], p)
    return thesis, _llm_premortem(data) or pre, "llm"
