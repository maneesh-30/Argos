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
DEFAULT_TOPIC_WEIGHT = 0.5

# Contribution sizes, all in percentage points (pp) of probability.
MOMENTUM_CAP, MOMENTUM_SCALE = 3.0, 25            # 3-month relative return -> +-3pp
REVERSAL_CAP, REVERSAL_SCALE = 1.5, 10            # 1-month overshoot fades -> +-1.5pp
NEWS_CAP, NEWS_SATURATION = 8, 2.5                # tanh-saturating company-news effect
GROWTH_CAP, GROWTH_SATURATION = 2.5, 0.25         # tanh-saturating profit-growth effect
RATE_CAP, RATE_PP_PER_UNIT = 6.0, 2               # strength 1.0 == 50 bps; sensitivity is per 25 bps
MIN_PRICE_EFFECT = 0.3                            # smaller market-signal moves are not shown
MIN_FUNDAMENTAL_EFFECT = 0.2                      # smaller fundamental / macro moves are not shown
MAX_CITES = 6
PP_DECIMALS = 1


def _clamp(x: float, cap: float) -> float:
    """Bound x to [-cap, cap]."""
    return max(-cap, min(cap, x))


def company_facts(ticker: str, facts: list[Fact], store: EvidenceStore) -> list[Fact]:
    """Facts from this stock's own documents, excluding macro rate news."""
    return [f for f in facts if store.docs[f.doc_id].ticker == ticker and f.topic not in {"rates"}]


def is_fundamental(f: Fact) -> bool:
    """True for facts from the structured fundamentals document rather than news."""
    return f.source == FUND_SOURCE


def profit_growth(facts: list[Fact]) -> tuple[float, Fact] | None:
    """Year-on-year quarterly profit growth from the fundamentals document, if present."""
    for f in facts:
        m = re.search(r"quarterly profit (grew|fell) (\d+(?:\.\d+)?)%", f.quote)
        if is_fundamental(f) and m:
            return (1 if m.group(1) == "grew" else -1) * float(m.group(2)) / 100, f
    return None


def macro_rate_facts(facts: list[Fact]) -> list[Fact]:
    """Rate facts with a clear direction (hike or cut); these move every stock through its sector sensitivity."""
    return [f for f in facts if f.topic == "rates" and f.polarity != 0]


def _momentum(m: Metrics) -> list[Contribution]:
    """Medium-term relative momentum: a weak but real effect."""
    mom = _clamp(m.values["rel_60d"] * MOMENTUM_SCALE, MOMENTUM_CAP)
    if abs(mom) >= MIN_PRICE_EFFECT:
        return [Contribution("3-month momentum vs Nifty", round(mom, PP_DECIMALS), ["M:rel_60d"])]
    return []


def _reversal(m: Metrics) -> list[Contribution]:
    """Short-term reversal: sharp 1-month outperformance tends to fade a little."""
    rev = _clamp(-m.values["rel_20d"] * REVERSAL_SCALE, REVERSAL_CAP)
    if abs(rev) >= MIN_PRICE_EFFECT:
        return [Contribution("1-month overshoot tends to fade", round(rev, PP_DECIMALS), ["M:rel_20d"])]
    return []


def _news_weight(f: Fact) -> float:
    """Signed weight of one news fact: polarity x strength x source trust x topic importance."""
    return f.polarity * f.strength * f.trust * TOPIC_WEIGHT.get(f.topic, DEFAULT_TOPIC_WEIGHT)


def _news_group(title: str, group: list[Fact]) -> list[Contribution]:
    """One saturating contribution for a same-direction group of news facts (none if the group is empty)."""
    if not group:
        return []
    delta = NEWS_CAP * math.tanh(sum(_news_weight(f) for f in group) / NEWS_SATURATION)
    return [Contribution(f"{title} ({len(group)} fact{'s' if len(group) > 1 else ''})",
                         round(delta, PP_DECIMALS), [f.id for f in group][:MAX_CITES])]


def _company_news(company: list[Fact]) -> list[Contribution]:
    """Positive and negative company news, each saturating so many weak items cannot dominate."""
    news = [f for f in company if not is_fundamental(f)]
    return (_news_group("Positive company news", [f for f in news if f.polarity > 0])
            + _news_group("Negative company news", [f for f in news if f.polarity < 0]))


def _fundamentals(company: list[Fact]) -> list[Contribution]:
    """Year-on-year profit growth (earnings momentum).

    Valuation (P/E, P/B) is shown and debated but not scored: on its own it says little about 4 weeks."""
    pg = profit_growth(company)
    if not pg:
        return []
    g, f = pg
    delta = GROWTH_CAP * math.tanh(g / GROWTH_SATURATION)
    if abs(delta) >= MIN_FUNDAMENTAL_EFFECT:
        return [Contribution(f"Profit growth {'+' if g >= 0 else '-'}{abs(g) * 100:.0f}% y/y (fundamentals)",
                             round(delta, PP_DECIMALS), [f.id])]
    return []


def _rates(ticker: str, facts: list[Fact]) -> list[Contribution]:
    """Macro interest-rate moves, mapped through the sector's rate sensitivity."""
    rf = macro_rate_facts(facts)
    if not rf:
        return []
    best = max(rf, key=lambda f: f.trust * f.strength)
    sens = RATE_SENSITIVITY.get(sector_of(ticker), 0.0)
    delta = _clamp(best.polarity * sens * best.strength * RATE_PP_PER_UNIT * best.trust, RATE_CAP)
    if abs(delta) >= MIN_FUNDAMENTAL_EFFECT:
        move = "hike" if best.polarity > 0 else "cut"
        return [Contribution(f"Interest-rate {move} vs {sector_of(ticker)} sector sensitivity",
                             round(delta, PP_DECIMALS), [best.id])]
    return []


def contributions(ticker: str, m: Metrics, facts: list[Fact], store: EvidenceStore) -> list[Contribution]:
    """Every bounded, cited move away from the base rate, in a fixed order for the waterfall."""
    company = company_facts(ticker, facts, store)
    return (_momentum(m) + _reversal(m) + _company_news(company)
            + _fundamentals(company) + _rates(ticker, facts))


# Humility: shrink toward 50% when evidence conflicts or the stock is very volatile.
DISAGREEMENT_SHRINK = 0.4         # fully split evidence removes 40% of the edge
VOL_FREE = 0.25                   # annualised volatility below this carries no penalty
VOL_PENALTY_SLOPE = 1.2
VOL_PENALTY_CAP = 0.4
CONFLICT_SHOWN = 0.2              # disagreement at or above this is named as a reason
MIN_SHRINK_SHOWN = 0.002          # smaller humility steps are not shown in the waterfall
MIN_CAP_SHOWN = 0.001             # smaller hard-cap steps are not shown
PROB_DECIMALS = 3
EPSILON = 1e-9

# Label thresholds on |p - 0.5|.
NO_EDGE_BELOW = 0.03
SLIGHT_BELOW = 0.08
MODERATE_BELOW = 0.15


def disagreement(contribs: list[Contribution]) -> float:
    """0 = all evidence points one way, 1 = evidence is evenly split."""
    up = sum(c.delta for c in contribs if c.delta > 0)
    down = -sum(c.delta for c in contribs if c.delta < 0)
    if up + down < EPSILON:
        return 0.0
    return round(2 * min(up, down) / (up + down), 2)


def probability(base: float, contribs: list[Contribution], vol_ann: float) -> tuple[float, list[Contribution]]:
    """Base rate plus contributions, then humility shrinkage and the hard cap; returns (p, waterfall steps)."""
    p = base + sum(c.delta for c in contribs) / 100
    steps = list(contribs)
    # Shrink toward 50% when evidence conflicts or the stock is very volatile (noisier = less knowable).
    d = disagreement(contribs)
    vol_pen = max(0.0, min(VOL_PENALTY_CAP, (vol_ann - VOL_FREE) * VOL_PENALTY_SLOPE))
    shrink = 1 - DISAGREEMENT_SHRINK * d - vol_pen
    shrunk = 0.5 + (p - 0.5) * shrink
    if abs(shrunk - p) >= MIN_SHRINK_SHOWN:
        why = []
        if d >= CONFLICT_SHOWN:
            why.append("evidence conflicts")
        if vol_pen > 0:
            why.append("high volatility")
        steps.append(Contribution("Humility adjustment (" + (" and ".join(why) or "uncertainty") + ")",
                                  round((shrunk - p) * 100, PP_DECIMALS), ["M:vol_ann"]))
    clamped = max(P_MIN, min(P_MAX, shrunk))
    if abs(clamped - shrunk) >= MIN_CAP_SHOWN:
        steps.append(Contribution("Hard cap: no call above 80% or below 20%", round((clamped - shrunk) * 100, PP_DECIMALS)))
    return round(clamped, PROB_DECIMALS), steps


def label(p: float) -> tuple[str, str]:
    """(direction, confidence label) for a probability; small edges are called 'no edge'."""
    edge = p - 0.5
    if abs(edge) < NO_EDGE_BELOW:
        return "no edge", "coin flip: no meaningful edge"
    direction = "outperform" if edge > 0 else "underperform"
    size = abs(edge)
    conf = "slight lean" if size < SLIGHT_BELOW else ("moderate lean" if size < MODERATE_BELOW else "strong lean")
    return direction, conf
