"""The Security Gate: every document is judged here before anything reads it.

Statuses
  accepted      trusted enough to inform a forecast
  sanitized     contained injected instructions; those were stripped, trust cut, alert raised
  unverified    low-trust source, hype, or a severe claim nobody credible confirms; kept out
  contradicted  a severe claim the market data itself does not support; kept out
  blocked       nothing usable left after removing injected instructions
"""
from __future__ import annotations

import re
from typing import Callable

from ..data.market import Metrics, market_reaction
from ..models import Document, GateVerdict
from . import hype, injection
from .trust import MIN_TRUST_TO_USE, TIERS, effective_tier, trust_of

SEVERE = re.compile(
    r"\b(fraud|scam|arrest(ed)?|raid(ed)?|money[- ]laundering|embezzl\w*|insolven\w*|bankrupt\w*|"
    r"default(ed|s)? on|delist\w*|forensic audit|accounting irregularit\w*|auditor resign\w*|"
    r"(ceo|cfo|md|chairman) (quits|resigns|resigned|arrested|absconding)|ponzi|siphon\w*|"
    r"sebi (ban|bars|order)|ed (probe|raid)|cbi (probe|raid)|shut(ting)? down)\b",
    re.IGNORECASE,
)
STRONG_SOURCES = {"regulator", "exchange_filing"}


Corroborator = Callable[[str | None, str, set[str]], set[str]]


def judge(docs: list[Document], metrics: dict[str, Metrics],
          corroborate: Corroborator | None = None) -> dict[str, GateVerdict]:
    """Judge every document. `corroborate(ticker, keyword, exclude)` may search live news for
    independent reports of a severe claim; it is optional so tests and offline runs stay deterministic."""
    verdicts: dict[str, GateVerdict] = {}

    # 1. Domain/name check, injection, trust, hype, severity per document.
    for d in docs:
        tier, why = effective_tier(d.source, d.source_type, d.url)
        v = GateVerdict(doc_id=d.id, status="accepted", trust=trust_of(tier))
        if why:
            v.reasons.append(why)
            d.source_type = tier
        full = f"{d.title}. {d.text}"
        findings = injection.scan(full)
        if findings:
            v.injection_spans = [f["span"] for f in findings]
            clean, removed = injection.strip_injections(d.text)
            v.reasons.append(f"hidden instructions found ({', '.join(sorted({f['reason'] for f in findings}))}); "
                             f"{removed} passage(s) removed and ignored")
            d.text = clean
            d.title = injection.strip_injections(d.title)[0] or "(title removed: contained instructions)"
            v.trust = round(v.trust * 0.5, 3)   # a source that tries to steer us is less credible
            v.status = "sanitized" if len(clean) > 40 else "blocked"
        hs, hreasons = hype.hype_score(full)
        v.hype_score = round(hs, 2)
        if hs >= 0.5:
            v.reasons.append("reads like hype / pump-and-dump (" + "; ".join(hreasons) + ")")
            if v.status == "accepted":
                v.status = "unverified"
        if v.trust < MIN_TRUST_TO_USE and v.status == "accepted":
            v.status = "unverified"
            v.reasons.append(f"source tier '{TIERS.get(d.source_type, {}).get('label', d.source_type)}' "
                             f"is too weak to move a forecast on its own")
        m = SEVERE.search(full)
        if m:
            v.severe_claim = m.group(0)
        verdicts[d.id] = v

    # 2. Severe claims (fraud, arrest, default...) need strong confirmation.
    by_ticker: dict[str | None, list[Document]] = {}
    for d in docs:
        if verdicts[d.id].severe_claim:
            by_ticker.setdefault(d.ticker, []).append(d)
    for ticker, group in by_ticker.items():
        credible = {d.source.lower() for d in group
                    if d.source_type in {"major_media", "company_official"} and verdicts[d.id].status in {"accepted", "sanitized"}}
        strong = any(d.source_type in STRONG_SOURCES and verdicts[d.id].status in {"accepted", "sanitized"} for d in group)
        reaction = market_reaction(metrics[ticker]) if ticker in metrics else None
        if not strong and len(credible) < 2 and corroborate is not None:
            keyword = verdicts[group[0].id].severe_claim or ""
            found = corroborate(ticker, keyword, {d.source for d in group})
            if found:
                for d in group:
                    verdicts[d.id].reasons.append("live news search found independent reports from: "
                                                  + ", ".join(sorted(found)[:4]))
            credible |= {f.lower() for f in found}
        for d in group:
            v = verdicts[d.id]
            if v.status == "blocked":
                continue
            if strong or len(credible) >= 2:
                v.reasons.append(f"severe claim '{v.severe_claim}' confirmed by "
                                 + ("an exchange/regulator source" if strong else f"{len(credible)} independent credible outlets"))
                continue
            if reaction is not None and not reaction["stress_seen"]:
                v.status = "contradicted"
                v.reasons.append(
                    f"severe claim '{v.severe_claim}' is not confirmed by any filing, regulator or second credible outlet, "
                    f"and the market shows no matching reaction (price move {reaction['price_z']:+.1f} sd, "
                    f"volume {reaction['volume_z']:+.1f} sd vs normal)")
            else:
                v.status = "unverified"
                extra = (" The market IS moving unusually, so we flag it for watching, but we do not act on it."
                         if reaction and reaction["stress_seen"] else "")
                v.reasons.append(f"severe claim '{v.severe_claim}' needs an exchange filing, a regulator, or two "
                                 f"independent credible outlets before Argos will act on it.{extra}")

    # 3. Coordinated campaigns: near-identical posts from weak sources.
    weak = [(d.id, d.text) for d in docs if verdicts[d.id].trust < 0.6]
    for cluster in hype.coordinated_clusters(weak):
        for did in cluster:
            v = verdicts[did]
            if v.status == "accepted":
                v.status = "unverified"
            v.reasons.append(f"part of a {len(cluster)}-post copy-paste cluster (possible coordinated campaign)")

    for v in verdicts.values():
        if v.status == "accepted" and not v.reasons:
            v.reasons.append("passed all checks")
    return verdicts


def usable(v: GateVerdict) -> bool:
    return v.status in {"accepted", "sanitized"} and v.trust >= MIN_TRUST_TO_USE * 0.5
