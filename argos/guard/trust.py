"""Source trust tiers. A claim is only as strong as where it came from.

A document's tier is decided from what it claims, then checked against its web address and its
outlet name; those checks can only lower trust, so a source cannot talk its way up a tier.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

TIERS: dict[str, dict[str, Any]] = {
    "regulator": {"trust": 0.95, "label": "Regulator / government (RBI, SEBI, MoF)"},
    "exchange_filing": {"trust": 0.92, "label": "Stock-exchange filing (NSE/BSE)"},
    "market_data": {"trust": 0.95, "label": "Market data (prices, volumes)"},
    "company_official": {"trust": 0.80, "label": "Company press release / earnings call"},
    "major_media": {"trust": 0.72, "label": "Established financial media"},
    "media": {"trust": 0.50, "label": "Other news site"},
    "blog": {"trust": 0.25, "label": "Blog / newsletter / forum"},
    "social": {"trust": 0.12, "label": "Social media post"},
    "anonymous": {"trust": 0.05, "label": "Anonymous / unknown source"},
}
FALLBACK_TIER = "anonymous"  # anything we cannot place is trusted least

MAJOR_OUTLETS = [
    "economic times",
    "economictimes",
    "livemint",
    "mint",
    "business standard",
    "moneycontrol",
    "reuters",
    "bloomberg",
    "hindu businessline",
    "the hindu",
    "financial express",
    "cnbc",
    "ndtv profit",
    "business today",
    "times of india",
    "press trust of india",
    "pti",
    "zee business",
    "the economic times",
]
SOCIAL_HINTS = ["twitter", "x.com", "telegram", "whatsapp", "reddit", "instagram", "facebook", "youtube"]
REGULATOR_HINTS = ["rbi", "reserve bank", "sebi", "pib", "ministry of finance"]
EXCHANGE_HINTS = ["nse", "bse", "national stock exchange", "bombay stock exchange"]
BLOG_HINTS = ["blog", "substack", "medium", "forum"]
ANONYMOUS_NAMES = {"unknown outlet", "unknown", "anonymous"}

# Checked in order: the first tier whose hints appear in the outlet name wins, so social beats
# regulator ("RBI on Twitter" is a tweet) and anything unmatched is ordinary "media".
OUTLET_HINTS: list[tuple[str, list[str]]] = [
    ("social", SOCIAL_HINTS),
    ("regulator", REGULATOR_HINTS),
    ("exchange_filing", EXCHANGE_HINTS),
    ("major_media", MAJOR_OUTLETS),
    ("blog", BLOG_HINTS),
]
DEFAULT_OUTLET_TIER = "media"

# Tiers an outlet NAME alone may push a document down to; a name cannot prove an official source.
NAME_DOWNGRADE_TIERS = {"social", "anonymous", "blog"}

MIN_TRUST_TO_USE = 0.30  # below this, an item never moves a forecast


def trust_of(source_type: str) -> float:
    """Trust score (0..1) of a tier; unknown tiers get the anonymous score."""
    trust: float = TIERS.get(source_type, TIERS[FALLBACK_TIER])["trust"]
    return trust


def classify_outlet(outlet: str) -> str:
    """Tier implied by an outlet's self-declared name (used when there is no better signal)."""
    o = (outlet or "").lower()
    if not o or o in ANONYMOUS_NAMES:
        return FALLBACK_TIER
    return next((tier for tier, hints in OUTLET_HINTS if any(h in o for h in hints)), DEFAULT_OUTLET_TIER)


# --- Domain check: the web address beats the name a source gives itself. -----------------
OFFICIAL_DOMAINS = {
    "rbi.org.in": "regulator",
    "sebi.gov.in": "regulator",
    "pib.gov.in": "regulator",
    "finmin.nic.in": "regulator",
    "mospi.gov.in": "regulator",
    "nseindia.com": "exchange_filing",
    "nseindia.in": "exchange_filing",
    "bseindia.com": "exchange_filing",
    "finance.yahoo.com": "market_data",
}
MAJOR_DOMAINS = {
    "economictimes.indiatimes.com",
    "livemint.com",
    "business-standard.com",
    "moneycontrol.com",
    "reuters.com",
    "bloomberg.com",
    "thehindubusinessline.com",
    "financialexpress.com",
    "cnbctv18.com",
    "ndtvprofit.com",
    "businesstoday.in",
    "timesofindia.indiatimes.com",
    "thehindu.com",
}
SOCIAL_DOMAINS = {
    "x.com",
    "twitter.com",
    "t.me",
    "telegram.me",
    "whatsapp.com",
    "reddit.com",
    "instagram.com",
    "facebook.com",
    "youtube.com",
    "youtu.be",
    "medium.com",
    "substack.com",
    "blogspot.com",
}
REDIRECT_HOST = "news.google.com"  # Google News redirect links hide the real domain
WWW_PREFIX = "www."


def domain_of(url: str) -> str:
    """Lower-cased host name of a URL (scheme optional), without a leading 'www.'."""
    host = (urlparse(url if "://" in (url or "") else f"https://{url}").hostname or "").lower()
    return host[len(WWW_PREFIX) :] if host.startswith(WWW_PREFIX) else host


def _match(host: str, domains: Iterable[str]) -> str | None:
    """The listed domain that `host` is, or is a sub-domain of; None if none matches."""
    return next((d for d in domains if host == d or host.endswith("." + d)), None)


def domain_tier(url: str) -> str | None:
    """Tier implied by a URL, or None for an unknown site or no URL."""
    host = domain_of(url) if url else ""
    if not host or REDIRECT_HOST in host:
        return None
    if d := _match(host, OFFICIAL_DOMAINS):
        return OFFICIAL_DOMAINS[d]
    if _match(host, MAJOR_DOMAINS):
        return "major_media"
    if _match(host, SOCIAL_DOMAINS):
        return "social"
    return DEFAULT_OUTLET_TIER


def effective_tier(source: str, source_type: str, url: str = "") -> tuple[str, str | None]:
    """The tier we actually trust, and why it differs from the claimed one (if it does).

    A source can claim to be the RBI; the web address and the outlet name cannot be faked as easily.
    Each check can only LOWER trust, never raise it.
    """
    claimed = source_type if source_type in TIERS else FALLBACK_TIER
    by_domain = domain_tier(url)
    if by_domain and trust_of(by_domain) < trust_of(claimed):
        return by_domain, (
            f"claims to be '{TIERS[claimed]['label']}' but its link is on "
            f"{domain_of(url)} ({TIERS[by_domain]['label']}); trust lowered"
        )
    by_name = classify_outlet(source)
    if by_name in NAME_DOWNGRADE_TIERS and trust_of(by_name) < trust_of(claimed):
        return by_name, (
            f"claims to be '{TIERS[claimed]['label']}' but the source '{source}' "
            f"looks like {TIERS[by_name]['label'].lower()}; trust lowered"
        )
    return claimed, None
