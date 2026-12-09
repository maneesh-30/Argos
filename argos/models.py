"""Core data structures shared by every stage of the pipeline."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


def now_iso() -> str:
    """Current UTC time, second precision, for provenance stamps."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256(text: str) -> str:
    """Hex SHA-256 of text: content fingerprints and stable ids."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Passage:
    """A citable chunk of a document (a few sentences)."""
    id: str            # e.g. "news-3f2a9c#p2"
    doc_id: str
    text: str


@dataclass
class Document:
    """One piece of evidence: a news item, a price-data note, a user-added feed item."""
    id: str
    title: str
    text: str
    source: str             # human-readable outlet / origin, e.g. "Economic Times", "yfinance"
    source_type: str        # key into argos.guard.trust.TIERS
    url: str = ""
    published: str = ""
    fetched_at: str = field(default_factory=now_iso)
    ticker: str | None = None   # None = market-wide / macro
    user_added: bool = False
    sha256: str = ""
    passages: list[Passage] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Fingerprint the content so the evidence pack can prove what was read."""
        if not self.sha256:
            self.sha256 = sha256(self.title + "\n" + self.text)

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict form for JSON export."""
        return asdict(self)


@dataclass
class GateVerdict:
    """What the security gate decided about one document."""
    doc_id: str
    status: str                  # accepted | unverified | contradicted | blocked
    trust: float                 # 0..1 from the source tier
    reasons: list[str] = field(default_factory=list)
    injection_spans: list[str] = field(default_factory=list)
    hype_score: float = 0.0
    severe_claim: str | None = None


@dataclass
class Fact:
    """A structured fact extracted by the quarantined reader. Only facts reach the agents."""
    id: str                 # e.g. "F3"
    passage_id: str
    doc_id: str
    quote: str              # must be a verbatim substring of the passage
    topic: str              # one of reader.TOPICS
    polarity: int           # +1 good for the stock, -1 bad, 0 neutral
    strength: float         # 0..1
    trust: float            # inherited from the source tier
    source: str = ""
    url: str = ""


@dataclass
class Argument:
    """One debater's case: its stance and cited points."""
    agent: str
    stance: str
    points: list[dict[str, Any]]   # {"text": str, "cites": [fact or metric ids]}


@dataclass
class Contribution:
    """One bounded, cited step in the probability waterfall."""
    label: str
    delta: float            # change in probability (percentage points)
    cites: list[str] = field(default_factory=list)


@dataclass
class Forecast:
    """The desk's final call on one stock, with its reasoning."""
    ticker: str
    name: str
    horizon_days: int
    probability: float               # P(stock beats Nifty 50 over horizon)
    base_rate: float
    contributions: list[Contribution]
    direction: str                   # "outperform" | "underperform" | "no edge"
    confidence_label: str
    thesis: str
    premortem: list[str]
    invalidation: list[str]
    disagreement: float
