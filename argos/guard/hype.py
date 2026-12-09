"""Hype and coordinated-campaign detection.

Pump-and-dump posts shout (hype words, capitals, exclamation marks, urgency) and are copy-pasted
across many accounts; both are cheap signals that a document should not move a forecast.
"""

from __future__ import annotations

import re

HYPE_TERMS = [
    "breaking",
    "multibagger",
    "multi-bagger",
    "to the moon",
    "rocket",
    "jackpot",
    "sure shot",
    "sure-shot",
    "guaranteed",
    "100%",
    "1000%",
    "double your money",
    "buy now",
    "sell now",
    "sell everything",
    "don't miss",
    "last chance",
    "insider tip",
    "upper circuit",
    "lower circuit",
    "operator",
    "pump",
    "act fast",
    "hurry",
    "urgent",
    "crash incoming",
    "going to zero",
    "next big",
    "secret",
]
URGENCY = re.compile(r"!{2,}|\bnow\b|\btoday only\b|\bimmediately\b", re.IGNORECASE)

# Score weights: each signal adds to a 0..1 hype score.
HYPE_WORD_WEIGHT = 0.22  # per hype word found
CAPS_WEIGHT = 0.6  # per unit of capital-letter share above CAPS_BASELINE
CAPS_BASELINE = 0.3  # normal headlines run up to ~30% capitals
EXCLAMATION_WEIGHT = 0.08  # per exclamation mark, up to MAX_EXCLAMATIONS_SCORED
MAX_EXCLAMATIONS_SCORED = 5
URGENCY_WEIGHT = 0.1  # per urgency phrase
MAX_SCORE = 1.0
# Thresholds for explaining the score to the user.
MAX_HYPE_WORDS_SHOWN = 5
CAPS_REASON_RATIO = 0.45
EXCLAMATION_REASON_COUNT = 2

SHINGLE_WORDS = 4  # words per shingle when comparing texts
CLUSTER_SIMILARITY = 0.5  # Jaccard similarity that counts as "near-identical"
MIN_CLUSTER_SIZE = 3  # posts needed before copies look like a campaign


def hype_score(text: str) -> tuple[float, list[str]]:
    """0 = calm reporting, 1 = pure pump/dump language."""
    t = text.lower()
    hits = [w for w in HYPE_TERMS if w in t]
    letters = [c for c in text if c.isalpha()]
    caps_ratio = sum(c.isupper() for c in letters) / max(len(letters), 1)
    excl = text.count("!")
    score = (
        HYPE_WORD_WEIGHT * len(hits)
        + CAPS_WEIGHT * max(0.0, caps_ratio - CAPS_BASELINE)
        + EXCLAMATION_WEIGHT * min(excl, MAX_EXCLAMATIONS_SCORED)
    )
    score += URGENCY_WEIGHT * len(URGENCY.findall(text))
    reasons = []
    if hits:
        reasons.append("hype words: " + ", ".join(hits[:MAX_HYPE_WORDS_SHOWN]))
    if caps_ratio > CAPS_REASON_RATIO:
        reasons.append(f"{caps_ratio:.0%} capital letters")
    if excl >= EXCLAMATION_REASON_COUNT:
        reasons.append(f"{excl} exclamation marks")
    return min(score, MAX_SCORE), reasons


WORD = re.compile(r"[a-z0-9]+")


def _shingles(text: str, k: int = SHINGLE_WORDS) -> frozenset[str]:
    """Set of k-word runs in `text`; a short text yields a single shingle."""
    words = WORD.findall(text.lower())
    return frozenset(" ".join(words[i : i + k]) for i in range(max(len(words) - k + 1, 1)))


def _jaccard_sets(sa: frozenset[str], sb: frozenset[str]) -> float:
    """Overlap of two shingle sets, 0 (disjoint) to 1 (identical)."""
    return len(sa & sb) / max(len(sa | sb), 1)


def jaccard(a: str, b: str) -> float:
    """Text similarity, 0 to 1, by shared word shingles."""
    return _jaccard_sets(_shingles(a), _shingles(b))


def coordinated_clusters(
    items: list[tuple[str, str]], threshold: float = CLUSTER_SIMILARITY, min_size: int = MIN_CLUSTER_SIZE
) -> list[list[str]]:
    """items = [(doc_id, text)]. Returns clusters of near-identical texts (copy-paste campaigns)."""
    parent = {d: d for d, _ in items}

    def find(x: str) -> str:
        """Union-find root of `x`, with path halving."""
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
