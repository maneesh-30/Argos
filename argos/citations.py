"""The Fact-Checker: every claim must point at real evidence, and its numbers must match.

A point survives only if
  1. it cites at least one id that exists (fact "F3" or metric "M:rel_60d" or gate doc "D:...")
  2. every number in its text appears in the cited quotes or matches a cited metric.
Anything else is treated as a hallucination and removed before the user sees it.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field

from .data.market import Metrics
from .models import Argument, Fact

NUM = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*\.?\d*")
PCT_KEYS = {"ret_1d", "ret_5d", "ret_20d", "ret_60d", "rel_20d", "rel_60d", "vol_ann", "drawdown",
            "max_dd_1y", "base_rate"}
METRIC_PREFIX = "M:"

# Numbers a point may use without citing them.
SMALL_COUNT_MAX = 5                              # small counts ("3 agents", "4 weeks")
FREE_NUMBERS = (20.0, 60.0, 50.0, 100.0)         # horizon/window words and percent bases
# A number matches evidence if within 6% of it, or within half a unit (rounding).
REL_TOLERANCE = 0.06
ABS_TOLERANCE = 0.51


@dataclass
class CitationReport:
    """Tally of the fact-check, kept so the UI can show how many claims survived and why others did not."""
    checked: int = 0
    passed: int = 0
    dropped: list[dict] = field(default_factory=list)

    @property
    def accuracy(self) -> float:
        """Share of checked points that passed (1.0 when nothing was checked)."""
        return self.passed / self.checked if self.checked else 1.0


def _nums(text: str) -> list[float]:
    """Absolute values of every number written in `text` (commas and trailing dots tolerated)."""
    out: list[float] = []
    for tok in NUM.findall(text):
        tok = tok.replace(",", "").rstrip(".")
        with contextlib.suppress(ValueError):      # "1.2.3" or a lone "." is not a number
            out.append(abs(float(tok)))
    return out


def _is_metric(cite: str, metrics: Metrics) -> bool:
    """Whether `cite` names a metric that exists, e.g. "M:rel_60d"."""
    return cite.startswith(METRIC_PREFIX) and cite[len(METRIC_PREFIX):] in metrics.values


def _valid_cites(cites: list[str], facts: dict[str, Fact], metrics: Metrics, allowed_extra: set[str]) -> list[str]:
    """The cited ids that point at real evidence."""
    return [c for c in cites if c in facts or _is_metric(c, metrics) or c in allowed_extra]


def _cite_numbers(cite: str, facts: dict[str, Fact], metrics: Metrics) -> list[float]:
    """Numbers a single valid citation backs up; percentage metrics count both as ratio and percent."""
    if cite in facts:
        return _nums(facts[cite].quote)
    if cite.startswith(METRIC_PREFIX):
        k = cite[len(METRIC_PREFIX):]
        v = metrics.values[k]
        return [abs(v * 100), abs(v)] if k in PCT_KEYS else [abs(v)]
    return _nums(cite)


def _is_free_number(n: float) -> bool:
    """Numbers that need no citation: small counts and the standard window/percent words."""
    return (n <= SMALL_COUNT_MAX and float(n).is_integer()) or n in FREE_NUMBERS


def _is_supported(n: float, allowed: list[float]) -> bool:
    """Whether `n` matches some evidence number within tolerance."""
    return any(abs(n - a) <= max(REL_TOLERANCE * a, ABS_TOLERANCE) for a in allowed)


def verify_point(text: str, cites: list[str], facts: dict[str, Fact], metrics: Metrics,
                 allowed_extra: set[str]) -> tuple[bool, str]:
    """Check one point: (passed, reason). It fails without a valid citation or with an unbacked number."""
    valid = _valid_cites(cites, facts, metrics, allowed_extra)
    if not valid:
        return False, "no valid citation"
    allowed = [n for c in valid for n in _cite_numbers(c, facts, metrics)] + [abs(metrics.last_price)]
    for n in _nums(text):
        if not _is_free_number(n) and not _is_supported(n, allowed):
            return False, f"number {n:g} not found in cited evidence"
    return True, "ok"


def check_arguments(args: list[Argument], facts: list[Fact], metrics: Metrics,
                    allowed_extra: set[str] | None = None) -> tuple[list[Argument], CitationReport]:
    """Drop every point that fails `verify_point`; returns the cleaned arguments and a report."""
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
