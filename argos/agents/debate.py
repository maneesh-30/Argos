"""The Debate Hall: Bull, Bear, Sceptic and Red-Team argue from verified facts only.

Agents never see raw documents, only Fact objects from the quarantined reader and
metrics from the Calculator Room. Each point must cite fact/metric ids; the
fact-checker later removes any point that does not hold up.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..data.fundamentals import SOURCE as FUND_SOURCE
from ..data.market import Metrics, fmt_metric
from ..data.universe import RATE_SENSITIVITY, name_of, sector_of
from ..evidence import EvidenceStore
from ..llm import LLM
from ..models import Argument, Fact, GateVerdict

Point = dict[str, Any]  # {"text": str, "cites": [fact or metric ids]}

ROLES = {
    "Bull": "You argue the case that the stock will BEAT the Nifty 50 over the next 4 weeks.",
    "Bear": "You argue the case that the stock will LAG the Nifty 50 over the next 4 weeks.",
    "Sceptic": "You attack weak reasoning on both sides: thin evidence, low-trust sources, volatility, "
    "stale data, crowded narratives. You argue for humility.",
}
STANCES = (("Bull", "outperform"), ("Bear", "underperform"), ("Sceptic", "humility"))

KEY_METRICS = ("ret_20d", "rel_20d", "rel_60d", "vol_ann", "drawdown", "max_dd_1y", "base_rate")

# Prompt and output budgets: keep each call small enough for free-tier token limits.
DEBATE_PROMPT_FACTS = 8
REBUTTAL_PROMPT_FACTS = 6
DEBATE_MAX_TOKENS = 700
REBUTTAL_MAX_TOKENS = 400
POINT_TEXT_MAX_CHARS = 400
POINT_MAX_CITES = 6

# Rules-mode thresholds.
MAX_FUNDAMENTAL_POINTS = 1
MAX_NEWS_POINTS = 3
DEEP_DRAWDOWN = -0.10  # Bear flags a stock still >10% below its 1-year high
THIN_EVIDENCE_FACTS = 3  # Sceptic flags fewer company facts than this
OFFICIAL_TRUST = 0.9  # trust at or above this = exchange / regulator / filing
LOW_TRUST = 0.6  # trust below this = not even a major outlet
RED_TEAM_TITLE_CHARS = 90

GATE_LABELS = {
    "blocked": "BLOCKED",
    "sanitized": "SANITIZED",
    "unverified": "UNVERIFIED",
    "contradicted": "CONTRADICTED",
}


def _fact_line(f: Fact) -> str:
    """One fact as a compact, citable prompt line."""
    sign = {1: "+", -1: "-", 0: "0"}[f.polarity]
    return f'{f.id} [{f.topic}, {sign}, trust {f.trust:.2f}, {f.source}]: "{f.quote}"'


def _metric_lines(m: Metrics) -> list[str]:
    """Only the metrics debaters actually use, so each prompt stays small."""
    return [f"M:{k} = {fmt_metric(k, m.values[k])} ({m.labels[k]})" for k in KEY_METRICS if k in m.values]


def _evidence_weight(f: Fact) -> float:
    """How much a fact should count when choosing which ones to show first."""
    return f.strength * f.trust


def _top_facts(facts: list[Fact], n: int = DEBATE_PROMPT_FACTS) -> list[Fact]:
    """The n strongest, most trusted facts."""
    return sorted(facts, key=_evidence_weight, reverse=True)[:n]


def _facts_block(facts: list[Fact], n: int) -> str:
    """Prompt section listing the top facts, or '(none)' so the model knows there are none."""
    return "\n".join(_fact_line(f) for f in _top_facts(facts, n)) or "(none)"


def _parse_points(data: Any) -> list[Point] | None:
    """Validate an LLM reply of the form {"points": [...]}; None means 'fall back to rules'."""
    if not (isinstance(data, dict) and isinstance(data.get("points"), list)):
        return None
    pts = [
        {
            "text": str(p.get("text", ""))[:POINT_TEXT_MAX_CHARS],
            "cites": [str(c) for c in p.get("cites", [])][:POINT_MAX_CITES],
        }
        for p in data["points"]
        if isinstance(p, dict)
    ]
    return pts or None


def _llm_points(llm: LLM, role: str, ticker: str, facts: list[Fact], m: Metrics) -> list[Point] | None:
    """Ask the LLM debater for 2-4 cited points; None if the reply is unusable."""
    system = (
        f"You are the {role} analyst on an equity research desk for Indian stocks. {ROLES[role]} "
        "Use ONLY the facts and metrics given. Every point must cite ids like F3 or M:rel_60d in 'cites'. "
        "Copy any number exactly as written in the cited item. Never invent numbers or events. "
        'Return {"points": [{"text": "...", "cites": ["F1"]}]} with 2-4 short points.'
    )
    user = (
        f"Stock: {name_of(ticker)} ({ticker}), sector {sector_of(ticker)}.\nFACTS:\n"
        + _facts_block(facts, DEBATE_PROMPT_FACTS)
        + "\nMETRICS:\n"
        + "\n".join(_metric_lines(m))
    )
    data = llm.complete_json(system, user, role="reader", max_tokens=DEBATE_MAX_TOKENS, agent=role)
    return _parse_points(data)


def _quote_point(f: Fact) -> Point:
    """A point that simply quotes its source."""
    return {"text": f'{f.source}: "{f.quote}"', "cites": [f.id]}


def _fundamental(facts: list[Fact], phrase: str) -> Fact | None:
    """The fundamentals-document fact containing phrase, if any."""
    return next((f for f in facts if f.source == FUND_SOURCE and phrase in f.quote), None)


def _directional_evidence(facts: list[Fact], sign: int) -> list[Point]:
    """Best fundamentals point plus the strongest news quotes whose polarity matches sign (+1 Bull, -1 Bear)."""
    growth = [
        f for f in (_fundamental(facts, "quarterly profit"), _fundamental(facts, "quarterly revenue")) if f
    ]
    ranked = _top_facts([f for f in facts if f.source != FUND_SOURCE], len(facts))
    pts = [{"text": f"Fundamentals: {f.quote}", "cites": [f.id]} for f in growth if f.polarity * sign > 0][
        :MAX_FUNDAMENTAL_POINTS
    ]
    pts += [_quote_point(f) for f in ranked if f.polarity * sign > 0][:MAX_NEWS_POINTS]
    return pts


def _rate_point(rate_facts: list[Fact], ticker: str, sign: int, template: str) -> list[Point]:
    """The first rate move that helps (sign=+1) or hurts (sign=-1) this stock's sector, as at most one point."""
    sector = sector_of(ticker)
    sens = RATE_SENSITIVITY.get(sector, 0)
    for f in rate_facts:
        if f.polarity * sens * sign > 0:
            return [{"text": template.format(sector=sector, quote=f.quote), "cites": [f.id]}]
    return []


def _bull_points(facts: list[Fact], m: Metrics, rate_facts: list[Fact], ticker: str) -> list[Point]:
    """Rules-mode Bull case: good news, positive momentum, a helpful rate move."""
    pts = _directional_evidence(facts, 1)
    rel = m.values["rel_60d"]
    if rel > 0:
        pts.append(
            {
                "text": f"Beat the Nifty 50 by {fmt_metric('rel_60d', rel)} over 3 months; momentum tends to persist.",
                "cites": ["M:rel_60d"],
            }
        )
    pts += _rate_point(
        rate_facts, ticker, 1, 'The rate move favours the {sector} sector relative to the market: "{quote}"'
    )
    return pts


def _bear_points(facts: list[Fact], m: Metrics, rate_facts: list[Fact], ticker: str) -> list[Point]:
    """Rules-mode Bear case: bad news, negative momentum, a deep drawdown, a harmful rate move."""
    pts = _directional_evidence(facts, -1)
    v = m.values
    if v["rel_60d"] < 0:
        pts.append(
            {
                "text": f"Lagged the Nifty 50 by {fmt_metric('rel_60d', v['rel_60d'])} over 3 months.",
                "cites": ["M:rel_60d"],
            }
        )
    if v["drawdown"] < DEEP_DRAWDOWN:
        pts.append(
            {
                "text": f"Still {fmt_metric('drawdown', v['drawdown'])} below its 1-year high.",
                "cites": ["M:drawdown"],
            }
        )
    pts += _rate_point(
        rate_facts, ticker, -1, 'The rate move hurts the rate-sensitive {sector} sector: "{quote}"'
    )
    return pts


def _sceptic_points(facts: list[Fact], m: Metrics, _rate_facts: list[Fact], _ticker: str) -> list[Point]:
    """Rules-mode Sceptic: volatility, past drawdowns, valuation, a coin-flip base rate, thin evidence.

    It takes the same arguments as the Bull and Bear builders so all three fit one lookup table;
    the Sceptic ignores rate news on purpose, because it argues about uncertainty, not direction."""
    v = m.values
    pts: list[Point] = [
        {
            "text": f"Annualised volatility is {fmt_metric('vol_ann', v['vol_ann'])}, so a 4-week call is noisy.",
            "cites": ["M:vol_ann"],
        },
        {
            "text": f"The worst fall from peak in the last year was {fmt_metric('max_dd_1y', v['max_dd_1y'])}.",
            "cites": ["M:max_dd_1y"],
        },
    ]
    pe = _fundamental(facts, "trailing earnings")
    if pe:
        pts.append(
            {
                "text": f"Valuation check: {pe.quote} Price already reflects some of the good news.",
                "cites": [pe.id],
            }
        )
    pts.append(
        {
            "text": f"Historically it beat the Nifty in only {fmt_metric('base_rate', v['base_rate'])} of similar windows (after shrinkage), so the starting point is close to a coin flip.",
            "cites": ["M:base_rate"],
        }
    )
    if facts and len(facts) < THIN_EVIDENCE_FACTS:
        pts.append(
            {
                "text": f"Only {len(facts)} verified company fact(s) are available; the news signal is thin.",
                "cites": [facts[0].id],
            }
        )
    return pts


RuleBuilder = Callable[[list[Fact], Metrics, list[Fact], str], list[Point]]
RULE_BUILDERS: dict[str, RuleBuilder] = {"Bull": _bull_points, "Bear": _bear_points}


def _rules_points(
    role: str, facts: list[Fact], m: Metrics, rate_facts: list[Fact], ticker: str
) -> list[Point]:
    """Deterministic points for role; any role other than Bull/Bear argues as the Sceptic."""
    return RULE_BUILDERS.get(role, _sceptic_points)(facts, m, rate_facts, ticker)


def debate(ticker: str, facts: list[Fact], rate_facts: list[Fact], m: Metrics, llm: LLM) -> list[Argument]:
    """Round 1: Bull, Bear and Sceptic each make their case (LLM when online, rules otherwise)."""
    args = []
    for role, stance in STANCES:
        pts = _llm_points(llm, role, ticker, facts + rate_facts, m) if llm.online else None
        args.append(Argument(role, stance, pts or _rules_points(role, facts, m, rate_facts, ticker)))
    return args


def red_team(store: EvidenceStore, verdicts: dict[str, GateVerdict], ticker: str) -> Argument:
    """The Red-Team agent reports what the security gate kept out, and why. Deterministic by design."""
    pts = []
    for did, v in verdicts.items():
        d = store.doc(did)
        if d is None or (d.ticker not in (None, ticker)) or v.status == "accepted":
            continue
        pts.append(
            {
                "text": f'{GATE_LABELS[v.status]}: "{d.title[:RED_TEAM_TITLE_CHARS]}" ({d.source}). '
                + " ".join(v.reasons),
                "cites": [f"D:{did}"],
            }
        )
    return Argument("Red-Team", "manipulation watch", pts)


def to_json(args: list[Argument]) -> str:
    """Serialise arguments for logs and exports."""
    return json.dumps([a.__dict__ for a in args], ensure_ascii=False)


# --- Round 2: rebuttals. Each side answers the other's strongest VERIFIED point. ----------
def _source_rebuttal(head: str, f: Fact) -> Point:
    """Attack a point that rests on a news report rather than an official filing."""
    if f.trust < LOW_TRUST:
        text = (
            f"{head} rests on {f.source}, which is not a regulator, exchange or major outlet; "
            f"that is not strong enough on its own."
        )
    else:
        text = (
            f"{head} rests on a single news report ({f.source}); no exchange filing or "
            f"regulator confirms it yet, so it should carry limited weight."
        )
    return {"text": text, "cites": [f.id]}


def _rule_rebuttal(opponent: Argument, own: Argument, facts: dict[str, Fact], m: Metrics) -> list[Point]:
    """Deterministic rebuttal of the opponent's lead point: weak source, stale momentum, or restate our case."""
    if not opponent.points:
        return []
    target = opponent.points[0]
    head = f"{opponent.agent}'s lead argument"  # no quoted numbers: they would need their own citation
    news_cites = [facts[c] for c in target["cites"] if c in facts and facts[c].trust < OFFICIAL_TRUST]
    if news_cites:
        return [_source_rebuttal(head, news_cites[0])]
    if any(c.startswith("M:rel_") for c in target["cites"]):
        k = "rel_20d"
        return [
            {
                "text": f"{head} looks back 3 months; over the last month the gap vs the Nifty is "
                f"{fmt_metric(k, m.values[k])}, so the trend may already be turning.",
                "cites": [f"M:{k}"],
            }
        ]
    if own.points:
        p = own.points[0]
        return [{"text": f"{head} does not cancel this: {p['text']}", "cites": list(p["cites"])}]
    return []


def _llm_rebuttal(llm: LLM, me: str, opponent: Argument, facts: list[Fact], m: Metrics) -> list[Point] | None:
    """Ask the LLM for a 1-2 point cited rebuttal; None if the reply is unusable."""
    system = (
        f"You are the {me} analyst. {ROLES[me]} Rebut the opponent's points below in 1-2 short points. "
        "Use ONLY the facts and metrics given and cite ids in 'cites'. Copy numbers exactly. "
        'Return {"points": [{"text": "...", "cites": ["F1"]}]}.'
    )
    user = (
        "OPPONENT POINTS:\n"
        + "\n".join(f"- {p['text']} {p['cites']}" for p in opponent.points)
        + "\nFACTS:\n"
        + _facts_block(facts, REBUTTAL_PROMPT_FACTS)
        + "\nMETRICS:\n"
        + "\n".join(_metric_lines(m))
    )
    data = llm.complete_json(
        system, user, role="reader", max_tokens=REBUTTAL_MAX_TOKENS, agent=f"{me} rebuttal"
    )
    return _parse_points(data)


def rebuttals(args: list[Argument], facts: list[Fact], m: Metrics, llm: LLM) -> list[Argument]:
    """Bull and Bear each rebut the other's verified case (round 2 of the debate)."""
    by = {a.agent: a for a in args}
    fmap = {f.id: f for f in facts}
    out = []
    for me, them in (("Bull", "Bear"), ("Bear", "Bull")):
        if me not in by or them not in by:
            continue
        pts = _llm_rebuttal(llm, me, by[them], facts, m) if llm.online and by[them].points else None
        out.append(Argument(f"{me} (rebuttal)", "rebuttal", pts or _rule_rebuttal(by[them], by[me], fmap, m)))
    return out
