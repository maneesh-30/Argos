"""Source trust tiers. A claim is only as strong as where it came from."""
from __future__ import annotations

TIERS: dict[str, dict] = {
    "regulator":        {"trust": 0.95, "label": "Regulator / government (RBI, SEBI, MoF)"},
    "exchange_filing":  {"trust": 0.92, "label": "Stock-exchange filing (NSE/BSE)"},
    "market_data":      {"trust": 0.95, "label": "Market data (prices, volumes)"},
    "company_official": {"trust": 0.80, "label": "Company press release / earnings call"},
    "major_media":      {"trust": 0.72, "label": "Established financial media"},
    "media":            {"trust": 0.50, "label": "Other news site"},
    "blog":             {"trust": 0.25, "label": "Blog / newsletter / forum"},
    "social":           {"trust": 0.12, "label": "Social media post"},
    "anonymous":        {"trust": 0.05, "label": "Anonymous / unknown source"},
}

MAJOR_OUTLETS = [
    "economic times", "economictimes", "livemint", "mint", "business standard", "moneycontrol",
    "reuters", "bloomberg", "hindu businessline", "the hindu", "financial express",
    "cnbc", "ndtv profit", "business today", "times of india", "press trust of india", "pti",
    "zee business", "the economic times",
]
SOCIAL_HINTS = ["twitter", "x.com", "telegram", "whatsapp", "reddit", "instagram", "facebook", "youtube"]

MIN_TRUST_TO_USE = 0.30   # below this, an item never moves a forecast


def trust_of(source_type: str) -> float:
    return TIERS.get(source_type, TIERS["anonymous"])["trust"]


def classify_outlet(outlet: str) -> str:
    o = (outlet or "").lower()
    if not o or o in {"unknown outlet", "unknown", "anonymous"}:
        return "anonymous"
    if any(h in o for h in SOCIAL_HINTS):
        return "social"
    if any(h in o for h in ["rbi", "reserve bank", "sebi", "pib", "ministry of finance"]):
        return "regulator"
    if any(h in o for h in ["nse", "bse", "national stock exchange", "bombay stock exchange"]):
        return "exchange_filing"
    if any(m in o for m in MAJOR_OUTLETS):
        return "major_media"
    if any(h in o for h in ["blog", "substack", "medium", "forum"]):
        return "blog"
    return "media"


# --- Domain check: the web address beats the name a source gives itself. -----------------
OFFICIAL_DOMAINS = {
    "rbi.org.in": "regulator", "sebi.gov.in": "regulator", "pib.gov.in": "regulator",
    "finmin.nic.in": "regulator", "mospi.gov.in": "regulator",
    "nseindia.com": "exchange_filing", "nseindia.in": "exchange_filing", "bseindia.com": "exchange_filing",
    "finance.yahoo.com": "market_data",
}
MAJOR_DOMAINS = {
    "economictimes.indiatimes.com", "livemint.com", "business-standard.com", "moneycontrol.com",
    "reuters.com", "bloomberg.com", "thehindubusinessline.com", "financialexpress.com",
    "cnbctv18.com", "ndtvprofit.com", "businesstoday.in", "timesofindia.indiatimes.com", "thehindu.com",
}
SOCIAL_DOMAINS = {
    "x.com", "twitter.com", "t.me", "telegram.me", "whatsapp.com", "reddit.com", "instagram.com",
    "facebook.com", "youtube.com", "youtu.be", "medium.com", "substack.com", "blogspot.com",
}


def domain_of(url: str) -> str:
    from urllib.parse import urlparse
    host = (urlparse(url if "://" in (url or "") else f"https://{url}").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _match(host: str, domains) -> str | None:
    return next((d for d in domains if host == d or host.endswith("." + d)), None)


def domain_tier(url: str) -> str | None:
    """Tier implied by a URL, or None for an unknown site or no URL."""
    host = domain_of(url) if url else ""
    if not host or "news.google.com" in host:
        return None                       # Google News redirect links hide the real domain
    if (d := _match(host, OFFICIAL_DOMAINS)):
        return OFFICIAL_DOMAINS[d]
    if _match(host, MAJOR_DOMAINS):
        return "major_media"
    if _match(host, SOCIAL_DOMAINS):
        return "social"
    return "media"


def effective_tier(source: str, source_type: str, url: str = "") -> tuple[str, str | None]:
    """The tier we actually trust, and why it differs from the claimed one (if it does).

    A source can claim to be the RBI; the web address and the outlet name cannot be faked as easily.
    Each check can only LOWER trust, never raise it.
    """
    claimed = source_type if source_type in TIERS else "anonymous"
    by_domain = domain_tier(url)
    if by_domain and trust_of(by_domain) < trust_of(claimed):
        return by_domain, (f"claims to be '{TIERS[claimed]['label']}' but its link is on "
                           f"{domain_of(url)} ({TIERS[by_domain]['label']}); trust lowered")
    by_name = classify_outlet(source)
    if by_name in {"social", "anonymous", "blog"} and trust_of(by_name) < trust_of(claimed):
        return by_name, (f"claims to be '{TIERS[claimed]['label']}' but the source '{source}' "
                         f"looks like {TIERS[by_name]['label'].lower()}; trust lowered")
    return claimed, None
