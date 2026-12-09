"""Live corroboration: before a severe claim (fraud, arrest, default...) can move a forecast,
look for independent reports of the same story in the last 7 days.

Only regulators, exchanges and established outlets count, and each outlet counts once.
A failed search never confirms anything: it just means "not corroborated".
"""
from __future__ import annotations

import logging
import re

from ..data.universe import UNIVERSE
from .trust import classify_outlet

log = logging.getLogger(__name__)
COUNTS = {"regulator", "exchange_filing", "major_media"}


def _stem(keyword: str) -> str:
    w = re.sub(r"[^a-z ]", "", keyword.lower()).split()
    return max(w, key=len)[:6] if w else ""


def live_search(ticker: str | None, keyword: str, exclude: set[str] | None = None) -> set[str]:
    """Outlets (by name) that independently report `keyword` about `ticker`. Never raises."""
    if not ticker or ticker not in UNIVERSE:
        return set()
    from ..data.news import fetch_rss
    stem, exclude = _stem(keyword), {e.lower() for e in (exclude or set())}
    try:
        docs = fetch_rss(f'{UNIVERSE[ticker]["query"]} {keyword}', ticker, limit=15, timeout=8, window="7d")
    except Exception as exc:          # offline, rate limited, blocked: treat as no corroboration
        log.warning("corroboration search failed for %s: %s", ticker, exc)
        return set()
    name = UNIVERSE[ticker]["name"].split()[0].lower()
    return {d.source for d in docs
            if classify_outlet(d.source) in COUNTS and d.source.lower() not in exclude
            and stem in d.text.lower() and name in d.text.lower()}
