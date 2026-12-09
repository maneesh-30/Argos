"""The Debate Hall: Bull, Bear, Sceptic and Red-Team argue from verified facts only.

Agents never see raw documents, only Fact objects from the quarantined reader and
metrics from the Calculator Room. Each point must cite fact/metric ids; the
fact-checker later removes any point that does not hold up.
"""
from __future__ import annotations

import json

from ..data.fundamentals import SOURCE as FUND_SOURCE
from ..data.market import Metrics, fmt_metric
from ..data.universe import name_of, sector_of
from ..evidence import EvidenceStore
from ..llm import LLM
from ..models import Argument, Fact, GateVerdict

ROLES = {
    "Bull": "You argue the case that the stock will BEAT the Nifty 50 over the next 4 weeks.",
    "Bear": "You argue the case that the stock will LAG the Nifty 50 over the next 4 weeks.",
    "Sceptic": "You attack weak reasoning on both sides: thin evidence, low-trust sources, volatility, "
               "stale data, crowded narratives. You argue for humility.",
}


def _fact_line(f: Fact) -> str:
    sign = {1: "+", -1: "-", 0: "0"}[f.polarity]
    return f'{f.id} [{f.topic}, {sign}, trust {f.trust:.2f}, {f.source}]: "{f.quote}"'


KEY_METRICS = ("ret_20d", "rel_20d", "rel_60d", "vol_ann", "drawdown", "max_dd_1y", "base_rate")


def _metric_lines(m: Metrics) -> list[str]:
    # Only the metrics debaters actually use: keeps each prompt small enough for free-tier token limits.
    return [f"M:{k} = {fmt_metric(k, m.values[k])} ({m.labels[k]})" for k in KEY_METRICS if k in m.values]


def _top_facts(facts: list[Fact], n: int = 8) -> list[Fact]:
    return sorted(facts, key=lambda f: f.strength * f.trust, reverse=True)[:n]


def _llm_points(llm: LLM, role: str, ticker: str, facts: list[Fact], m: Metrics) -> list[dict] | None:
    system = (f"You are the {role} analyst on an equity research desk for Indian stocks. {ROLES[role]} "
              "Use ONLY the facts and metrics given. Every point must cite ids like F3 or M:rel_60d in 'cites'. "
              "Copy any number exactly as written in the cited item. Never invent numbers or events. "
              'Return {"points": [{"text": "...", "cites": ["F1"]}]} with 2-4 short points.')
    user = (f"Stock: {name_of(ticker)} ({ticker}), sector {sector_of(ticker)}.\nFACTS:\n"
            + ("\n".join(_fact_line(f) for f in _top_facts(facts)) or "(none)")
            + "\nMETRICS:\n" + "\n".join(_metric_lines(m)))
    data = llm.complete_json(system, user, role="reader", max_tokens=700, agent=role)
    if isinstance(data, dict) and isinstance(data.get("points"), list):
        pts = [{"text": str(p.get("text", ""))[:400], "cites": [str(c) for c in p.get("cites", [])][:6]}
               for p in data["points"] if isinstance(p, dict)]
        return pts or None
    return None


def _quote_point(f: Fact) -> dict:
    return {"text": f'{f.source}: "{f.quote}"', "cites": [f.id]}


def _fundamental(facts: list[Fact], phrase: str) -> Fact | None:
    return next((f for f in facts if f.source == FUND_SOURCE and phrase in f.quote), None)


def _rules_points(role: str, facts: list[Fact], m: Metrics, rate_facts: list[Fact], ticker: str) -> list[dict]:
    v = m.values
    pts: list[dict] = []
    growth = [f for f in (_fundamental(facts, "quarterly profit"), _fundamental(facts, "quarterly revenue")) if f]
    news = [f for f in facts if f.source != FUND_SOURCE]
    ranked = sorted(news, key=lambda f: f.strength * f.trust, reverse=True)
    if role == "Bull":
        pts += [{"text": f"Fundamentals: {f.quote}", "cites": [f.id]} for f in growth if f.polarity > 0][:1]
        pts += [_quote_point(f) for f in ranked if f.polarity > 0][:3]
        if v["rel_60d"] > 0:
            pts.append({"text": f"Beat the Nifty 50 by {fmt_metric('rel_60d', v['rel_60d'])} over 3 months; momentum tends to persist.",
                        "cites": ["M:rel_60d"]})
        for f in rate_facts:
            from ..data.universe import RATE_SENSITIVITY
            if f.polarity * RATE_SENSITIVITY.get(sector_of(ticker), 0) > 0:
                pts.append({"text": f"The rate move favours the {sector_of(ticker)} sector relative to the market: \"{f.quote}\"", "cites": [f.id]})
                break
    elif role == "Bear":
        pts += [{"text": f"Fundamentals: {f.quote}", "cites": [f.id]} for f in growth if f.polarity < 0][:1]
        pts += [_quote_point(f) for f in ranked if f.polarity < 0][:3]
        if v["rel_60d"] < 0:
            pts.append({"text": f"Lagged the Nifty 50 by {fmt_metric('rel_60d', v['rel_60d'])} over 3 months.",
                        "cites": ["M:rel_60d"]})
        if v["drawdown"] < -0.10:
            pts.append({"text": f"Still {fmt_metric('drawdown', v['drawdown'])} below its 1-year high.", "cites": ["M:drawdown"]})
        for f in rate_facts:
            from ..data.universe import RATE_SENSITIVITY
            if f.polarity * RATE_SENSITIVITY.get(sector_of(ticker), 0) < 0:
                pts.append({"text": f"The rate move hurts the rate-sensitive {sector_of(ticker)} sector: \"{f.quote}\"", "cites": [f.id]})
                break
    else:  # Sceptic
        pts.append({"text": f"Annualised volatility is {fmt_metric('vol_ann', v['vol_ann'])}, so a 4-week call is noisy.",
                    "cites": ["M:vol_ann"]})
        pts.append({"text": f"The worst fall from peak in the last year was {fmt_metric('max_dd_1y', v['max_dd_1y'])}.",
                    "cites": ["M:max_dd_1y"]})
        pe = _fundamental(facts, "trailing earnings")
        if pe:
            pts.append({"text": f"Valuation check: {pe.quote} Price already reflects some of the good news.",
                        "cites": [pe.id]})
        pts.append({"text": f"Historically it beat the Nifty in only {fmt_metric('base_rate', v['base_rate'])} of similar windows (after shrinkage), so the starting point is close to a coin flip.",
                    "cites": ["M:base_rate"]})
        if len(facts) < 3 and facts:
            pts.append({"text": f"Only {len(facts)} verified company fact(s) are available; the news signal is thin.",
                        "cites": [facts[0].id]})
    return pts


def debate(ticker: str, facts: list[Fact], rate_facts: list[Fact], m: Metrics, llm: LLM) -> list[Argument]:
    args = []
    for role, stance in (("Bull", "outperform"), ("Bear", "underperform"), ("Sceptic", "humility")):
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
        icon = {"blocked": "BLOCKED", "sanitized": "SANITIZED", "unverified": "UNVERIFIED",
                "contradicted": "CONTRADICTED"}[v.status]
        pts.append({"text": f"{icon}: \"{d.title[:90]}\" ({d.source}). " + " ".join(v.reasons),
                    "cites": [f"D:{did}"]})
    return Argument("Red-Team", "manipulation watch", pts)


def to_json(args: list[Argument]) -> str:
    return json.dumps([a.__dict__ for a in args], ensure_ascii=False)


# --- Round 2: rebuttals. Each side answers the other's strongest VERIFIED point. ----------
def _rule_rebuttal(role: str, opponent: Argument, own: Argument, facts: dict[str, Fact], m: Metrics) -> list[dict]:
    if not opponent.points:
        return []
    target = opponent.points[0]
    head = f"{opponent.agent}'s lead argument"   # no quoted numbers: they would need their own citation
    news_cites = [facts[c] for c in target["cites"] if c in facts and facts[c].trust < 0.9]
    if news_cites:
        f = news_cites[0]
        if f.trust < 0.6:
            text = (f"{head} rests on {f.source}, which is not a regulator, exchange or major outlet; "
                    f"that is not strong enough on its own.")
        else:
            text = (f"{head} rests on a single news report ({f.source}); no exchange filing or "
                    f"regulator confirms it yet, so it should carry limited weight.")
        return [{"text": text, "cites": [f.id]}]
    if any(c.startswith("M:rel_") for c in target["cites"]):
        k = "rel_20d"
        return [{"text": f"{head} looks back 3 months; over the last month the gap vs the Nifty is "
                         f"{fmt_metric(k, m.values[k])}, so the trend may already be turning.", "cites": [f"M:{k}"]}]
    if own.points:
        p = own.points[0]
        return [{"text": f"{head} does not cancel this: {p['text']}", "cites": list(p["cites"])}]
    return []


def rebuttals(ticker: str, args: list[Argument], facts: list[Fact], m: Metrics, llm: LLM) -> list[Argument]:
    """Bull and Bear each rebut the other's verified case (round 2 of the debate)."""
    by = {a.agent: a for a in args}
    fmap = {f.id: f for f in facts}
    out = []
    for me, them in (("Bull", "Bear"), ("Bear", "Bull")):
        if me not in by or them not in by:
            continue
        pts = None
        if llm.online and by[them].points:
            system = (f"You are the {me} analyst. {ROLES[me]} Rebut the opponent's points below in 1-2 short points. "
                      "Use ONLY the facts and metrics given and cite ids in 'cites'. Copy numbers exactly. "
                      'Return {"points": [{"text": "...", "cites": ["F1"]}]}.')
            user = ("OPPONENT POINTS:\n" + "\n".join(f"- {p['text']} {p['cites']}" for p in by[them].points)
                    + "\nFACTS:\n" + ("\n".join(_fact_line(f) for f in _top_facts(facts, 6)) or "(none)")
                    + "\nMETRICS:\n" + "\n".join(_metric_lines(m)))
            data = llm.complete_json(system, user, role="reader", max_tokens=400, agent=f"{me} rebuttal")
            if isinstance(data, dict) and isinstance(data.get("points"), list):
                pts = [{"text": str(p.get("text", ""))[:400], "cites": [str(c) for c in p.get("cites", [])][:6]}
                       for p in data["points"] if isinstance(p, dict)] or None
        out.append(Argument(f"{me} (rebuttal)", "rebuttal",
                            pts or _rule_rebuttal(me, by[them], by[me], fmap, m)))
    return out
