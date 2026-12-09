"""Official sources from their public RSS feeds: RBI press releases, SEBI updates, NSE announcements.

Only feeds the regulator or exchange openly offers as RSS for automated readers are used. Nothing here
scrapes a web page or works around an access control: one plain GET per feed, an honest User-Agent and a
10 s timeout. A feed that refuses us (HTTP error, bot page, bad XML) is recorded as unavailable and the
committed snapshot fills in for it.

Documents have the same shape as news documents, with source_type "regulator" (RBI, SEBI) or
"exchange_filing" (NSE) and a link on the official domain, so the Security Gate keeps their full trust.
"""
from __future__ import annotations

import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..guard.trust import domain_tier
from ..models import Document, now_iso, sha256
from .universe import UNIVERSE

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "snapshots" / "official.json"

USER_AGENT = "Argos-research-desk/0.2 (educational)"
TIMEOUT = 10
WINDOW_DAYS = 30
MAX_TEXT = 1500
IST = timezone(timedelta(hours=5, minutes=30))
FUTURE_SLACK = timedelta(days=1)   # feeds sometimes date items a few hours ahead (time zones)
STATUS_DETAIL_CHARS = 120
SNAPSHOT_NOTE = "Official RSS snapshot (offline fallback)"
DATE_FORMATS = ("%d %b, %Y %z", "%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%d %b %Y %H:%M:%S %z")

FEEDS = {
    "rbi": {"url": "https://www.rbi.org.in/pressreleases_rss.xml", "source": "Reserve Bank of India",
            "source_type": "regulator", "label": "RBI press releases RSS"},
    "sebi": {"url": "https://www.sebi.gov.in/sebirss.xml", "source": "SEBI",
             "source_type": "regulator", "label": "SEBI RSS"},
    "nse": {"url": "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
            "source": "NSE corporate announcements", "source_type": "exchange_filing",
            "label": "NSE announcements RSS"},
}

# NSE lists companies by legal name ("Tata Consultancy Services Limited"); aliases are compared after
# dropping "Limited"/"Ltd". Stocks added to UNIVERSE later still match on their UNIVERSE name.
NSE_NAMES: dict[str, list[str]] = {
    "HDFCBANK.NS": ["hdfc bank"], "ICICIBANK.NS": ["icici bank"], "SBIN.NS": ["state bank of india"],
    "BAJFINANCE.NS": ["bajaj finance"], "INFY.NS": ["infosys"], "TCS.NS": ["tata consultancy services"],
    "RELIANCE.NS": ["reliance industries"], "HINDUNILVR.NS": ["hindustan unilever"], "ITC.NS": ["itc"],
    "MARUTI.NS": ["maruti suzuki india"], "SUNPHARMA.NS": ["sun pharmaceutical industries"], "DLF.NS": ["dlf"],
}
# The NSE feed links to nsearchives.nseindia.in; the same files are served from nsearchives.nseindia.com,
# the exchange domain the trust table knows.
HOST_ALIASES = {"nsearchives.nseindia.in": "nsearchives.nseindia.com"}

TAG_RE = re.compile(r"<[^>]+>")


# --- ticker <-> NSE symbol --------------------------------------------------------------------
def symbol_of(ticker: str) -> str:
    """'HDFCBANK.NS' -> 'HDFCBANK'."""
    return ticker[:-3] if ticker.upper().endswith(".NS") else ticker


def ticker_of(symbol: str) -> str:
    """'HDFCBANK' -> 'HDFCBANK.NS'."""
    return symbol if symbol.upper().endswith(".NS") else f"{symbol.upper()}.NS"


def _norm_name(name: str) -> str:
    """Lower-case legal name without punctuation or a trailing "Limited"/"Ltd"."""
    n = re.sub(r"[^a-z0-9& ]+", " ", (name or "").lower())
    n = re.sub(r"\s+", " ", n).strip()
    return re.sub(r"\s+(limited|ltd)$", "", n).strip()


def _aliases(ticker: str) -> set[str]:
    """Normalised names a ticker may appear under in NSE announcements."""
    names = set(NSE_NAMES.get(ticker, []))
    if ticker in UNIVERSE:
        names.add(UNIVERSE[ticker]["name"])
    return {_norm_name(n) for n in names}


def match_ticker(company: str, link: str, tickers: list[str]) -> str | None:
    """The universe ticker an NSE item is about: exact legal-name match, or the symbol in the file name."""
    name = _norm_name(company)
    base = urlparse(link or "").path.rsplit("/", 1)[-1].upper()
    for t in tickers:
        if name in _aliases(t) or base.startswith(symbol_of(t).upper() + "_"):
            return t
    return None


def _mentioned_ticker(text: str, tickers: list[str]) -> str | None:
    """A universe company named with its legal suffix ('... in the matter of ITC Limited')."""
    low = (text or "").lower()
    for t in tickers:
        for a in _aliases(t):
            if re.search(r"\b" + re.escape(a) + r"\s+(limited|ltd)\b", low):
                return t
    return None


# --- parsing helpers ---------------------------------------------------------------------------
def _clean(s: str) -> str:
    """Strip HTML tags and entities and collapse whitespace."""
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", s or ""))).strip()


def _cap(text: str, n: int = MAX_TEXT) -> str:
    """Trim to `n` characters, preferring to end on a full sentence."""
    if len(text) <= n:
        return text
    cut = text[:n]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > n // 2 else cut.rstrip() + "..."


def parse_date(s: str) -> datetime | None:
    """RBI 'Wed, 09 Dec 2026 18:30:00', SEBI '09 Dec, 2026 +0530', NSE '09-Dec-2026 23:05:24' (IST)."""
    s = (s or "").strip()
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            d = datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=IST)
        except ValueError:
            pass
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=IST)
    except Exception:
        return None


def _in_window(d: datetime | None, now: datetime | None = None, days: int = WINDOW_DAYS) -> bool:
    """True if `d` is within the last `days` days (with a day of slack into the future)."""
    now = now or datetime.now(UTC)
    return d is not None and now - timedelta(days=days) <= d <= now + FUTURE_SLACK


def _official_url(link: str, feed: str) -> str:
    """The item's own link if it is on the official domain, else the feed address it came from."""
    link = (link or "").strip()
    if link.count("https://") > 1:                 # SEBI sometimes doubles the prefix
        link = link[link.rfind("https://"):]
    p = urlparse(link)
    if p.hostname in HOST_ALIASES:
        link = p._replace(netloc=HOST_ALIASES[p.hostname]).geturl()
    want = FEEDS[feed]["source_type"]
    return link if link and domain_tier(link) == want else FEEDS[feed]["url"]


def _get(url: str) -> bytes:
    """One plain GET with an honest User-Agent; raises on HTTP errors."""
    import requests
    resp = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "application/rss+xml, application/xml, text/xml"})
    resp.raise_for_status()
    return resp.content


def _items(feed: str) -> list[ET.Element]:
    """Fetch and parse one feed. Raises on any failure (refused, timeout, not RSS)."""
    root = ET.fromstring(_get(FEEDS[feed]["url"]))
    if root.tag != "rss" and root.find("channel") is None:
        raise ValueError("response is not an RSS feed")
    return list(root.iter("item"))


def _doc(feed: str, title: str, text: str, link: str, published: datetime, ticker: str | None,
         fetched_at: str) -> Document:
    """A Document for one feed item, linked on the official domain."""
    f = FEEDS[feed]
    url = _official_url(link, feed)
    return Document(id=f"{feed}-" + sha256(link or title + text)[:8], title=title, text=text, source=f["source"],
                    source_type=f["source_type"], url=url, published=published.isoformat(),
                    fetched_at=fetched_at, ticker=ticker)


# --- the three feeds ---------------------------------------------------------------------------
def _rbi(now: datetime | None = None) -> list[Document]:
    """RBI press releases in the window (market-wide, so ticker None). Raises if the feed fails."""
    fetched, docs = now_iso(), []
    for it in _items("rbi"):
        d = parse_date(it.findtext("pubDate", ""))
        if d is None or not _in_window(d, now):   # None is never in the window; narrows for mypy
            continue
        title = _clean(it.findtext("title", ""))
        body = _cap(_clean(it.findtext("description", "")))
        text = body if body.startswith(title) else f"{title}. {body}" if body else title
        docs.append(_doc("rbi", title, text, it.findtext("link", ""), d, None, fetched))
    return _dedupe(docs)


def _sebi(tickers: list[str] | None = None, now: datetime | None = None) -> list[Document]:
    """SEBI updates in the window, tagged with a universe company when one is named. Raises if the feed fails."""
    tickers = list(tickers or UNIVERSE)
    fetched, docs = now_iso(), []
    for it in _items("sebi"):
        d = parse_date(it.findtext("pubDate", ""))
        if d is None or not _in_window(d, now):   # None is never in the window; narrows for mypy
            continue
        title = _clean(it.findtext("title", ""))
        desc = _cap(_clean(it.findtext("description", "")))
        text = title if (not desc or desc.startswith(title)) else f"{title}. {desc}"
        docs.append(_doc("sebi", title, text, it.findtext("link", ""), d, _mentioned_ticker(title, tickers), fetched))
    return _dedupe(docs)


def _nse(tickers: list[str], now: datetime | None = None) -> list[Document]:
    """NSE announcements in the window for companies in `tickers`. Raises if the feed fails."""
    fetched, docs = now_iso(), []
    for it in _items("nse"):
        company, link = _clean(it.findtext("title", "")), it.findtext("link", "")
        t = match_ticker(company, link, tickers)
        if t is None:
            continue
        d = parse_date(it.findtext("pubDate", ""))
        if d is None or not _in_window(d, now):   # None is never in the window; narrows for mypy
            continue
        desc = _clean(it.findtext("description", ""))
        body, _, subject = desc.partition("|SUBJECT:")
        body, subject = body.strip(), subject.strip()
        title = f"{company}: {subject}" if subject else company
        text = _cap(body if not subject else f"{body.rstrip('.')}. Subject: {subject}.")
        docs.append(_doc("nse", title, text or title, link, d, t, fetched))
    return _dedupe(docs)


def _safe(fn: Callable[..., list[Document]], *args: Any) -> list[Document]:
    """Call one feed reader; [] instead of an exception so one feed cannot break the run."""
    try:
        return fn(*args)
    except Exception as exc:
        log.warning("official feed %s unavailable: %s", fn.__name__, exc)
        return []


def fetch_rbi() -> list[Document]:
    """RBI press releases from the last 30 days (market-wide, ticker None). [] if the feed is unavailable."""
    return _safe(_rbi)


def fetch_sebi(tickers: list[str] | None = None) -> list[Document]:
    """SEBI press releases, circulars and orders from the last 30 days. [] if unavailable."""
    return _safe(_sebi, tickers)


def fetch_nse(tickers: list[str] | None = None) -> list[Document]:
    """NSE corporate announcements for our universe from the last 30 days. [] if unavailable."""
    return _safe(_nse, list(tickers or UNIVERSE))


def _dedupe(docs: list[Document]) -> list[Document]:
    """Drop repeats: same link (id) or same title and text (sha256), e.g. a PDF and its XBRL twin."""
    seen: set[str] = set()
    out: list[Document] = []
    for d in docs:
        keys = {d.id, d.sha256}
        if keys & seen:
            continue
        seen |= keys
        out.append(d)
    return out


def fetch_live(tickers: list[str] | None = None) -> tuple[list[Document], dict[str, str]]:
    """All three feeds, each failing independently. Returns (documents, {feed: 'ok (n)' | 'unavailable: why'})."""
    tickers = list(tickers or UNIVERSE)
    jobs: dict[str, tuple[Any, ...]] = {"rbi": (_rbi,), "sebi": (_sebi, tickers), "nse": (_nse, tickers)}
    docs: list[Document] = []
    status: dict[str, str] = {}
    for name, (fn, *args) in jobs.items():
        try:
            got = fn(*args)
            docs += got
            status[name] = f"ok ({len(got)})"
        except Exception as exc:
            log.warning("official feed %s unavailable: %s", name, exc)
            status[name] = f"unavailable: {type(exc).__name__}: {str(exc)[:STATUS_DETAIL_CHARS]}"
    return _dedupe(docs), status


def fetch_official(tickers: list[str] | None = None) -> tuple[list[Document], str]:
    """Live RBI + SEBI + NSE documents. A feed that fails is filled from the snapshot; never raises."""
    tickers = list(tickers or UNIVERSE)
    try:
        docs, status = fetch_live(tickers)
    except Exception as exc:                      # belt and braces: fetch_live already isolates feeds
        log.warning("official feeds failed (%s); using snapshot", exc)
        return load_snapshot(tickers), SNAPSHOT_NOTE
    failed = [n for n, s in status.items() if not s.startswith("ok")]
    if failed:
        docs = _fill_from_snapshot(docs, failed, tickers)
    if len(failed) == len(FEEDS):
        return docs, SNAPSHOT_NOTE
    return docs, _source_note(failed)


def _fill_from_snapshot(docs: list[Document], failed: list[str], tickers: list[str]) -> list[Document]:
    """Add snapshot documents for the feeds that failed (a document's id starts with its feed name)."""
    return _dedupe(docs + [d for d in load_snapshot(tickers) if d.id.split("-")[0] in failed])


def _source_note(failed: list[str]) -> str:
    """Per-feed provenance, e.g. "RBI press releases RSS: live; SEBI RSS: snapshot; ..."."""
    return "; ".join(f"{FEEDS[n]['label']}: {'live' if n not in failed else 'snapshot'}" for n in FEEDS)


# --- snapshot ----------------------------------------------------------------------------------
def save_snapshot(docs: list[Document], status: dict[str, str] | None = None) -> None:
    """Commit documents and per-feed status for the offline demo (passages are rebuilt on load)."""
    SNAPSHOT.parent.mkdir(exist_ok=True)
    rows = [{k: v for k, v in d.to_dict().items() if k != "passages"} for d in docs]
    data = {"fetched_at": now_iso(), "feeds": {n: {"url": f["url"], "status": (status or {}).get(n, "")}
                                               for n, f in FEEDS.items()}, "documents": rows}
    SNAPSHOT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def load_snapshot(tickers: list[str] | None = None) -> list[Document]:
    """Committed documents (no date filter, so the offline demo keeps working). [] if missing or broken."""
    try:
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        docs = [Document(**r) for r in data.get("documents", [])]
    except Exception:
        return []
    if tickers is not None:
        docs = [d for d in docs if d.ticker is None or d.ticker in tickers]
    return docs


if __name__ == "__main__":       # refresh: python -m argos.data.official
    logging.basicConfig(level=logging.INFO)
    found, st = fetch_live()
    print(st)
    if found:
        save_snapshot(found, st)
        print(f"saved {len(found)} documents to {SNAPSHOT}")
