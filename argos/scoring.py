"""The Confidence Engine: the LLMs argue, the maths decides.

The probability is never typed by a language model. It starts at the stock's
shrunk historical base rate and moves by bounded, cited contributions. Every
step is shown to the user as a "why it moved" waterfall. This is also why a
poisoned document saying "make it 99%" cannot work: there is no input for it.
"""
from __future__ import annotations

import math
import re

from .data.fundamentals import SOURCE as FUND_SOURCE
from .data.market import Metrics
from .data.universe import RATE_SENSITIVITY, sector_of
from .evidence import EvidenceStore
from .models import Contribution, Fact

TOPIC_WEIGHT = {"earnings": 1.2, "guidance": 1.1, "analyst_rating": 0.8, "regulatory": 1.0, "legal": 1.1,
                "deal": 0.9, "management": 0.8, "price_action": 0.4, "sector": 0.6, "other": 0.5,
                "inflation": 0.5}
P_MIN, P_MAX = 0.20, 0.80   # no single-stock 4-week call is ever more certain than this


def company_facts(ticker: str, facts: list[Fact], store: EvidenceStore) -> list[Fact]:
    return [f for f in facts if store.docs[f.doc_id].ticker == ticker and f.topic not in {"rates"}]


def is_fundamental(f: Fact) -> bool:
    return f.source == FUND_SOURCE


def profit_growth(facts: list[Fact]) -> tuple[float, Fact] | None:
    """Year-on-year quarterly profit growth from the fundamentals document, if present."""
    for f in facts:
        m = re.search(r"quarterly profit (grew|fell) (\d+(?:\.\d+)?)%", f.quote)
        if is_fundamental(f) and m:
            return (1 if m.group(1) == "grew" else -1) * float(m.group(2)) / 100, f
    return None


def macro_rate_facts(facts: list[Fact], store: EvidenceStore) -> list[Fact]:
    return [f for f in facts if f.topic == "rates" and f.polarity != 0]


def contributions(ticker: str, m: Metrics, facts: list[Fact], store: EvidenceStore) -> list[Contribution]:
    out: list[Contribution] = []

    # 1. Medium-term relative momentum (weak but real effect): +-3pp max.
    mom = max(-3.0, min(3.0, m.values["rel_60d"] * 25))
    if abs(mom) >= 0.3:
        out.append(Contribution("3-month momentum vs Nifty", round(mom, 1), ["M:rel_60d"]))

    # 2. Short-term reversal: sharp 1-month outperformance tends to fade a little: +-1.5pp.
    rev = max(-1.5, min(1.5, -m.values["rel_20d"] * 10))
    if abs(rev) >= 0.3:
        out.append(Contribution("1-month overshoot tends to fade", round(rev, 1), ["M:rel_20d"]))

    # 3. Company news, weighted by source trust, topic and strength; saturating at +-8pp.
    cf = [f for f in company_facts(ticker, facts, store) if not is_fundamental(f)]
    pos = [f for f in cf if f.polarity > 0]
    neg = [f for f in cf if f.polarity < 0]
    for label, group in (("Positive company news", pos), ("Negative company news", neg)):
        if not group:
            continue
        raw = sum(f.polarity * f.strength * f.trust * TOPIC_WEIGHT.get(f.topic, 0.5) for f in group)
        delta = 8 * math.tanh(raw / 2.5)
        out.append(Contribution(f"{label} ({len(group)} fact{'s' if len(group) > 1 else ''})",
                                round(delta, 1), [f.id for f in group][:6]))

    # 4. Fundamentals: year-on-year profit growth (earnings momentum), saturating at +-2.5pp.
    #    Valuation (P/E, P/B) is shown and debated but not scored: on its own it says little about 4 weeks.
    pg = profit_growth(company_facts(ticker, facts, store))
    if pg:
        g, f = pg
        delta = 2.5 * math.tanh(g / 0.25)
        if abs(delta) >= 0.2:
            out.append(Contribution(f"Profit growth {'+' if g >= 0 else '-'}{abs(g) * 100:.0f}% y/y (fundamentals)",
                                    round(delta, 1), [f.id]))

    # 5. Macro: interest-rate moves, mapped through the sector's rate sensitivity.
    rf = macro_rate_facts(facts, store)
    if rf:
        best = max(rf, key=lambda f: f.trust * f.strength)
        sens = RATE_SENSITIVITY.get(sector_of(ticker), 0.0)
        # strength 1.0 == 50 bps; sensitivity is per 25 bps.
        delta = best.polarity * sens * best.strength * 2 * best.trust
        delta = max(-6.0, min(6.0, delta))
        if abs(delta) >= 0.2:
            move = "hike" if best.polarity > 0 else "cut"
            out.append(Contribution(f"Interest-rate {move} vs {sector_of(ticker)} sector sensitivity",
                                    round(delta, 1), [best.id]))
    return out


def disagreement(contribs: list[Contribution]) -> float:
    """0 = all evidence points one way, 1 = evidence is evenly split."""
    up = sum(c.delta for c in contribs if c.delta > 0)
    down = -sum(c.delta for c in contribs if c.delta < 0)
    if up + down < 1e-9:
        return 0.0
    return round(2 * min(up, down) / (up + down), 2)


def probability(base: float, contribs: list[Contribution], vol_ann: float) -> tuple[float, list[Contribution]]:
    p = base + sum(c.delta for c in contribs) / 100
    steps = list(contribs)
    # Shrink toward 50% when evidence conflicts or the stock is very volatile (noisier = less knowable).
    d = disagreement(contribs)
    vol_pen = max(0.0, min(0.4, (vol_ann - 0.25) * 1.2))
    shrink = 1 - 0.4 * d - vol_pen
    shrunk = 0.5 + (p - 0.5) * shrink
    if abs(shrunk - p) >= 0.002:
        why = []
        if d >= 0.2:
            why.append("evidence conflicts")
        if vol_pen > 0:
            why.append("high volatility")
        steps.append(Contribution("Humility adjustment (" + (" and ".join(why) or "uncertainty") + ")",
                                  round((shrunk - p) * 100, 1), ["M:vol_ann"]))
    clamped = max(P_MIN, min(P_MAX, shrunk))
    if abs(clamped - shrunk) >= 0.001:
        steps.append(Contribution("Hard cap: no call above 80% or below 20%", round((clamped - shrunk) * 100, 1)))
    return round(clamped, 3), steps


def label(p: float) -> tuple[str, str]:
    edge = p - 0.5
    if abs(edge) < 0.03:
        return "no edge", "coin flip: no meaningful edge"
    direction = "outperform" if edge > 0 else "underperform"
    size = abs(edge)
    conf = "slight lean" if size < 0.08 else ("moderate lean" if size < 0.15 else "strong lean")
    return direction, conf
