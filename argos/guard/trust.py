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
