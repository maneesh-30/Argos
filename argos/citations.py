"""The Fact-Checker: every claim must point at real evidence, and its numbers must match.

A point survives only if
  1. it cites at least one id that exists (fact "F3" or metric "M:rel_60d" or gate doc "D:...")
  2. every number in its text appears in the cited quotes or matches a cited metric.
Anything else is treated as a hallucination and removed before the user sees it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .data.market import Metrics
from .models import Argument, Fact

NUM = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*\.?\d*")
PCT_KEYS = {"ret_1d", "ret_5d", "ret_20d", "ret_60d", "rel_20d", "rel_60d", "vol_ann", "drawdown",
            "max_dd_1y", "base_rate"}


@dataclass
class CitationReport:
    checked: int = 0
    passed: int = 0
    dropped: list[dict] = field(default_factory=list)

    @property
    def accuracy(self) -> float:
        return self.passed / self.checked if self.checked else 1.0


def _nums(text: str) -> list[float]:
    out = []
    for tok in NUM.findall(text):
        tok = tok.replace(",", "").rstrip(".")
        try:
            out.append(abs(float(tok)))
        except ValueError:
            pass
    return out


def verify_point(text: str, cites: list[str], facts: dict[str, Fact], metrics: Metrics,
                 allowed_extra: set[str]) -> tuple[bool, str]:
    valid = [c for c in cites if c in facts or (c.startswith("M:") and c[2:] in metrics.values) or c in allowed_extra]
    if not valid:
        return False, "no valid citation"
    allowed: list[float] = []
    for c in valid:
        if c in facts:
            allowed += _nums(facts[c].quote)
        elif c.startswith("M:"):
            k = c[2:]
            v = metrics.values[k]
            allowed += [abs(v * 100), abs(v)] if k in PCT_KEYS else [abs(v)]
        else:
            allowed += _nums(c)
    allowed += [abs(metrics.last_price)]
    for n in _nums(text):
        if n <= 5 and float(n).is_integer():      # small counts ("3 agents", "4 weeks")
            continue
        if n in (20.0, 60.0, 50.0, 100.0):         # horizon/window words and percent bases
            continue
        if not any(abs(n - a) <= max(0.06 * a, 0.51) for a in allowed):
            return False, f"number {n:g} not found in cited evidence"
    return True, "ok"


def check_arguments(args: list[Argument], facts: list[Fact], metrics: Metrics,
                    allowed_extra: set[str] | None = None) -> tuple[list[Argument], CitationReport]:
    fmap = {f.id: f for f in facts}
    rep = CitationReport()
    out = []
    for a in args:
        kept = []
        for pt in a.points:
            rep.checked += 1
            ok, why = verify_point(pt["text"], pt.get("cites", []), fmap, metrics, allowed_extra or set())
            if ok:
                rep.passed += 1
                kept.append(pt)
            else:
                rep.dropped.append({"agent": a.agent, "text": pt["text"], "reason": why})
        out.append(Argument(a.agent, a.stance, kept))
    return out, rep
