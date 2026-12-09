"""The Judge: writes the thesis, the pre-mortem and invalidation triggers.

The Judge explains the probability; it does not choose it (see scoring.py).
Any percentage it writes that differs from the engine's number is removed.
"""
from __future__ import annotations

import math
import re

from ..data.market import Metrics, fmt_metric
from ..data.universe import name_of
from ..llm import LLM
from ..models import Argument, Contribution

PCT = re.compile(r"\b\d{1,3}(\.\d+)?\s*%")


def _rules(ticker: str, p: float, direction: str, conf: str, contribs: list[Contribution],
           args: list[Argument], m: Metrics, n_kept_out: int) -> tuple[str, list[str]]:
    name = name_of(ticker)
    ups = sorted([c for c in contribs if c.delta > 0], key=lambda c: -c.delta)
    downs = sorted([c for c in contribs if c.delta < 0], key=lambda c: c.delta)
    if direction == "no edge":
        head = f"Argos sees no meaningful edge on {name}: a {p:.0%} chance of beating the Nifty 50 over the next 4 weeks."
    else:
        verb = "beat" if direction == "outperform" else "lag"
        chance = p if direction == "outperform" else 1 - p
        head = (f"Argos has a {conf} that {name} will {verb} the Nifty 50 over the next 4 weeks "
                f"({chance:.0%} chance; {p:.0%} chance of beating it).")
    body = []
    if ups:
        body.append(f"Main support: {ups[0].label.lower()} [{', '.join(ups[0].cites[:3])}].")
    if downs:
        body.append(f"Main counterweight: {downs[0].label.lower()} [{', '.join(downs[0].cites[:3])}].")
    body.append(f"It started from a historical base rate of {fmt_metric('base_rate', m.values['base_rate'])} [M:base_rate].")
    if n_kept_out:
        body.append(f"{n_kept_out} feed item(s) were kept out by the security gate and had no effect on this number.")
    premortem = []
    for c in (downs if direction == "outperform" else ups)[:2]:
        premortem.append(f"The {c.label.lower()} turns out to matter more than we weighted it.")
    premortem.append("A market-wide sell-off or rally swamps company-specific news (4 weeks is short).")
    premortem.append("A material event happens that is not yet in our feed (results, a filing, a regulatory order).")
    return " ".join([head] + body), premortem[:3]


def invalidation(ticker: str, direction: str, m: Metrics, horizon: int = 20) -> list[str]:
    sigma = m.values["vol_ann"] * math.sqrt(horizon / 252)
    px = m.last_price
    down, up = px * (1 - 1.5 * sigma), px * (1 + 1.5 * sigma)
    if direction == "outperform":
        lvl = f"Thesis is wrong if the price closes below ₹{down:,.0f} (a 1.5-sigma 4-week fall from ₹{px:,.0f})."
    elif direction == "underperform":
        lvl = f"Thesis is wrong if the price closes above ₹{up:,.0f} (a 1.5-sigma 4-week rise from ₹{px:,.0f})."
    else:
        lvl = f"A move outside ₹{down:,.0f}-₹{up:,.0f} would show the market found an edge we missed."
    return [lvl, "Re-run immediately if an exchange filing, RBI decision or results announcement arrives."]


def judge(ticker: str, p: float, direction: str, conf: str, contribs: list[Contribution],
          args: list[Argument], m: Metrics, n_kept_out: int, llm: LLM) -> tuple[str, list[str], str]:
    thesis, pre = _rules(ticker, p, direction, conf, contribs, args, m, n_kept_out)
    author = "rules"
    if llm.online:
        system = ("You are the Judge of an equity research desk. You receive a probability computed by a "
                  "transparent scoring engine, its contributions, and the debaters' cited points. Write a "
                  "thesis of at most 90 words explaining the call, citing ids in square brackets like [F2] or "
                  "[M:rel_60d]. Use the given probability exactly; never state any other probability. Then a "
                  "pre-mortem: 3 short ways this call could be wrong. No advice, no promises, no buy/sell orders. "
                  'Return {"thesis": "...", "premortem": ["...", "...", "..."]}.')
        user = (f"Stock {name_of(ticker)}; P(beat Nifty 50 in 4 weeks) = {p:.0%} ({direction}, {conf}).\n"
                "Contributions (pp): " + "; ".join(f"{c.label}: {c.delta:+.1f} {c.cites}" for c in contribs) +
                "\nDebate:\n" + "\n".join(f"{a.agent}: " + " | ".join(f"{pt['text']} {pt.get('cites')}" for pt in a.points)
                                          for a in args))
        data = llm.complete_json(system, user, role="judge", max_tokens=700, agent="Judge")
        if isinstance(data, dict) and data.get("thesis"):
            t = str(data["thesis"])[:900]
            allowed = {f"{p:.0%}", f"{1 - p:.0%}"}
            t = PCT.sub(lambda mm: mm.group(0) if mm.group(0).replace(" ", "") in allowed else "[number removed]", t)
            thesis, author = t, "llm"
            if isinstance(data.get("premortem"), list) and data["premortem"]:
                pre = [str(x)[:200] for x in data["premortem"][:3]]
    return thesis, pre, author
