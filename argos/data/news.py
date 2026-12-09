"""Live news via Google News RSS (free, no key), with an offline snapshot fallback."""
from __future__ import annotations

import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus

from ..guard.trust import classify_outlet
from ..models import Document, sha256
from .universe import UNIVERSE

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
NEWS_SNAPSHOT = ROOT / "snapshots" / "news.json"
RSS = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
MACRO_QUERIES = ["RBI repo rate policy", "India inflation CPI", "Nifty 50 market"]
TAG_RE = re.compile(r"<[^>]+>")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", s or ""))).strip()


def fetch_rss(query: str, ticker: str | None, limit: int = 8, timeout: int = 12,
              window: str = "30d") -> list[Document]:
    import requests
    resp = requests.get(RSS.format(q=quote_plus(f"{query} when:{window}")), timeout=timeout,
                        headers={"User-Agent": "Mozilla/5.0 (Argos research bot)"})
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    docs: list[Document] = []
    for item in root.iter("item"):
        title = _clean(item.findtext("title", ""))
        outlet_el = item.find("source")
        outlet = _clean((outlet_el.text or "") if outlet_el is not None else "") or "Unknown outlet"
        # Google News titles end with " - Outlet"; strip it for cleaner quotes.
        if title.endswith(" - " + outlet):
            title = title[: -len(" - " + outlet)]
        desc = _clean(item.findtext("description", ""))
        text = title if (not desc or desc.startswith(title)) else f"{title}. {desc}"
        pub = item.findtext("pubDate", "")
        try:
            pub = parsedate_to_datetime(pub).isoformat()
        except Exception:
            pass
        url = item.findtext("link", "")
        docs.append(Document(
            id="news-" + sha256(url or title)[:8], title=title, text=text, source=outlet,
            source_type=classify_outlet(outlet), url=url, published=pub, ticker=ticker,
        ))
        if len(docs) >= limit:
            break
    return docs


def fetch_news(tickers: list[str], limit: int = 6) -> tuple[list[Document], str]:
    """News for the given tickers plus macro headlines. Falls back to the snapshot."""
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(UNIVERSE[t]["query"] + " share", t, limit) for t in tickers] + [(q, None, 4) for q in MACRO_QUERIES]

    def _safe(job):
        try:
            return fetch_rss(*job)
        except Exception as exc:
            log.warning("news query failed %s: %s", job[0], exc)
            return []
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            docs = [d for batch in pool.map(_safe, jobs) for d in batch]
        if not docs:
            raise RuntimeError("no news returned")
        return _dedupe(docs), "Google News RSS (live)"
    except Exception as exc:
        log.warning("Live news unavailable (%s); using snapshot", exc)
        return load_snapshot(tickers), "Google News RSS snapshot (offline fallback)"


def _dedupe(docs: list[Document]) -> list[Document]:
    seen, out = set(), []
    for d in docs:
        if d.id not in seen:
            seen.add(d.id)
            out.append(d)
    return out


def save_snapshot(docs: list[Document]) -> None:
    NEWS_SNAPSHOT.parent.mkdir(exist_ok=True)
    rows = [{k: v for k, v in d.to_dict().items() if k != "passages"} for d in docs]
    NEWS_SNAPSHOT.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


def load_snapshot(tickers: list[str] | None = None) -> list[Document]:
    if not NEWS_SNAPSHOT.exists():
        return []
    rows = json.loads(NEWS_SNAPSHOT.read_text(encoding="utf-8"))
    docs = [Document(**r) for r in rows]
    if tickers is not None:
        docs = [d for d in docs if d.ticker is None or d.ticker in tickers]
    return docs
