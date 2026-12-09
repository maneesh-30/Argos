"""Live corroboration: before a severe claim (fraud, arrest, default...) can move a forecast,
look for independent reports of the same story in the last 7 days.

Only regulators, exchanges and established outlets count, and each outlet counts once.
A failed search never confirms anything: it just means "not corroborated".
"""

from __future__ import annotations

import logging
import re

from ..data.universe import UNIVERSE
from ..models import Document
from .trust import classify_outlet

log = logging.getLogger(__name__)
COUNTS = {"regulator", "exchange_filing", "major_media"}  # tiers whose reports corroborate

SEARCH_WINDOW = "7d"  # only recent reports can confirm a fresh claim
SEARCH_LIMIT = 15  # news items fetched per search
SEARCH_TIMEOUT_S = 8  # seconds; a slow search must not stall the gate
STEM_LENGTH = 6  # "arrested" -> "arrest", so word forms still match


def _stem(keyword: str) -> str:
    """Crude stem of the longest word in `keyword`, used to spot the claim in other reports."""
    w = re.sub(r"[^a-z ]", "", keyword.lower()).split()
    return max(w, key=len)[:STEM_LENGTH] if w else ""


def live_search(ticker: str | None, keyword: str, exclude: set[str] | None = None) -> set[str]:
    """Outlets (by name) that independently report `keyword` about `ticker`. Never raises."""
    if not ticker or ticker not in UNIVERSE:
        return set()
    docs = _search_news(ticker, keyword)
    stem, excluded = _stem(keyword), {e.lower() for e in (exclude or set())}
    company = UNIVERSE[ticker]["name"].split()[0].lower()
    return {d.source for d in docs if _corroborates(d, stem, company, excluded)}


def _search_news(ticker: str, keyword: str) -> list[Document]:
    """Recent news for the company and keyword; an empty list if the search fails for any reason."""
    from ..data.news import fetch_rss  # imported late so tests (and offline runs) can swap it

    try:
        return fetch_rss(
            f"{UNIVERSE[ticker]['query']} {keyword}",
            ticker,
            limit=SEARCH_LIMIT,
            timeout=SEARCH_TIMEOUT_S,
            window=SEARCH_WINDOW,
        )
    except Exception as exc:  # offline, rate limited, blocked: treat as no corroboration
        log.warning("corroboration search failed for %s: %s", ticker, exc)
        return []


def _corroborates(d: Document, stem: str, company: str, excluded: set[str]) -> bool:
    """A credible outlet, not one of the original sources, reporting the same claim about the company."""
    text = d.text.lower()
    return (
        classify_outlet(d.source) in COUNTS
        and d.source.lower() not in excluded
        and stem in text
        and company in text
    )
