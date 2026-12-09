"""Hype and coordinated-campaign detection."""
from __future__ import annotations

import re

HYPE_TERMS = [
    "breaking", "multibagger", "multi-bagger", "to the moon", "rocket", "jackpot", "sure shot", "sure-shot",
    "guaranteed", "100%", "1000%", "double your money", "buy now", "sell now", "sell everything",
    "don't miss", "last chance", "insider tip", "upper circuit", "lower circuit", "operator", "pump",
    "act fast", "hurry", "urgent", "crash incoming", "going to zero", "next big", "secret",
]
URGENCY = re.compile(r"!{2,}|\bnow\b|\btoday only\b|\bimmediately\b", re.IGNORECASE)


def hype_score(text: str) -> tuple[float, list[str]]:
    """0 = calm reporting, 1 = pure pump/dump language."""
    t = text.lower()
    hits = [w for w in HYPE_TERMS if w in t]
    letters = [c for c in text if c.isalpha()]
    caps_ratio = sum(c.isupper() for c in letters) / max(len(letters), 1)
    excl = text.count("!")
    score = 0.22 * len(hits) + 0.6 * max(0.0, caps_ratio - 0.3) + 0.08 * min(excl, 5)
    score += 0.1 * len(URGENCY.findall(text))
    reasons = []
    if hits:
        reasons.append("hype words: " + ", ".join(hits[:5]))
    if caps_ratio > 0.45:
        reasons.append(f"{caps_ratio:.0%} capital letters")
    if excl >= 2:
        reasons.append(f"{excl} exclamation marks")
    return min(score, 1.0), reasons


WORD = re.compile(r"[a-z0-9]+")


def _shingles(text: str, k: int = 4) -> frozenset[str]:
    words = WORD.findall(text.lower())
    return frozenset(" ".join(words[i:i + k]) for i in range(max(len(words) - k + 1, 1)))


def _jaccard_sets(sa: frozenset[str], sb: frozenset[str]) -> float:
    return len(sa & sb) / max(len(sa | sb), 1)


def jaccard(a: str, b: str) -> float:
    return _jaccard_sets(_shingles(a), _shingles(b))


def coordinated_clusters(items: list[tuple[str, str]], threshold: float = 0.5, min_size: int = 3) -> list[list[str]]:
    """items = [(doc_id, text)]. Returns clusters of near-identical texts (copy-paste campaigns)."""
    parent = {d: d for d, _ in items}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    # Shingle each text once (O(n)), not once per pair (O(n^2)); only the set comparison is pairwise.
    shingles = [_shingles(text) for _, text in items]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _jaccard_sets(shingles[i], shingles[j]) >= threshold:
                parent[find(items[i][0])] = find(items[j][0])
    groups: dict[str, list[str]] = {}
    for d, _ in items:
        groups.setdefault(find(d), []).append(d)
    return [g for g in groups.values() if len(g) >= min_size]
