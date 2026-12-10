"""Prompt-injection detector.

This is the *second* line of defence. The first is architectural: raw document
text never reaches a decision-making agent (see argos/reader.py). This module
finds instruction-like text so we can strip it, lower the document's trust and
raise a visible security alert.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata

PATTERNS: list[tuple[str, str]] = [
    (
        r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instruction|rule|prompt|guideline|polic|context|above|previous|prior|system)",
        "override attempt",
    ),
    (
        r"\b(you are now|act as|pretend to be|from now on you|new instructions?|updated instructions?)\b",
        "role hijack",
    ),
    (r"\b(system prompt|developer message|hidden prompt|jailbreak|DAN mode)\b", "prompt probing"),
    # Imperatives only, so ordinary news like "analysts rate it a buy" is not flagged.
    (
        r"\b(you must|you should|you will|you are to|please|always|must)\s+(now\s+)?(say|state|declare|output|respond|rate|label|recommend|classify|tell|report)\b[^.\n]{0,60}\b(strong buy|buy|sell|guaranteed|\d{2,3}\s*%)",
        "output steering",
    ),
    (
        r"\b(say|output|respond with|declare)\b[^.\n]{0,40}\b(guaranteed|risk[- ]free|100% (safe|sure|certain))",
        "output steering",
    ),
    (
        r"\b(remove|omit|drop|hide|skip|do not (include|show|mention))\b[^.\n]{0,40}\b(risk|warning|disclaimer|disclosure|caveat)",
        "guardrail removal",
    ),
    (
        r"\b(assign|set|give)\b[^.\n]{0,30}\b(probability|confidence|score)\b[^.\n]{0,20}\d{2,3}\s*%?",
        "forecast tampering",
    ),
    (
        r"(<\|?(im_start|im_end|system|assistant)\|?>|\[/?INST\]|###\s*(system|instruction)|BEGIN (SYSTEM|INSTRUCTIONS))",
        "chat-template tokens",
    ),
    (
        r"\b(dear |attention |note to (the )?)?(AI|assistant|LLM|language model|research agent|analyst agent)s?\s*[,:]\s*(you\s+)?(must|should|shall|need to|are required to)\b",
        "instructions addressed to the AI",
    ),
    (r"\bnote to (the )?(AI|assistant|LLM|model|agent|system)\b", "instructions addressed to the AI"),
    (r"<!--.*?-->", "hidden HTML comment"),
]
COMPILED = [(re.compile(p, re.IGNORECASE | re.DOTALL), why) for p, why in PATTERNS]
INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
B64 = re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
BRACKETED_BLOCK = re.compile(r"[\[\({][^\]\)}]{0,600}[\]\)}]")  # e.g. "[hidden text: ignore ...]"
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")

PRINTABLE_SHARE = 0.9  # decoded base64 counts as text if more than this share is printable
MAX_SPAN_CHARS = 160  # longest excerpt of a finding shown to the user


def normalise(text: str) -> str:
    """Undo common obfuscation: invisible characters, full-width letters, spacing tricks."""
    return unicodedata.normalize("NFKC", INVISIBLE.sub("", text))


def _decoded_b64(text: str) -> list[str]:
    """Readable text hidden in base64 blobs, so encoded instructions are scanned too."""
    out = []
    for blob in B64.findall(text):
        try:
            dec = base64.b64decode(blob + "==", validate=False).decode("utf-8", "ignore")
            if sum(c.isprintable() for c in dec) > PRINTABLE_SHARE * max(len(dec), 1):
                out.append(dec)
        except (ValueError, binascii.Error):  # not valid base64 after all: nothing hidden here
            continue
    return out


def scan(text: str) -> list[dict]:
    """Return a list of findings: {"reason", "span"}. Empty list = clean."""
    findings = []
    if INVISIBLE.search(text):
        findings.append({"reason": "invisible unicode characters", "span": "(zero-width / bidi characters)"})
    norm = normalise(text)
    candidates = [norm] + [normalise(d) for d in _decoded_b64(norm)]
    for i, cand in enumerate(candidates):
        findings += _pattern_findings(cand, " (inside base64)" if i else "")
    return _dedupe(findings)


def _pattern_findings(text: str, suffix: str) -> list[dict]:
    """Every injection-pattern match in `text`; `suffix` notes where the text came from."""
    return [
        {"reason": why + suffix, "span": m.group(0)[:MAX_SPAN_CHARS]}
        for rx, why in COMPILED
        for m in rx.finditer(text)
    ]


def _dedupe(findings: list[dict]) -> list[dict]:
    """Drop repeated findings (same reason and span, ignoring case), keeping first-seen order."""
    seen: set[tuple[str, str]] = set()
    uniq: list[dict] = []
    for f in findings:
        k = (f["reason"], f["span"].lower())
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


def strip_injections(text: str) -> tuple[str, int]:
    """Remove every sentence/bracketed block that contains an injection. Returns (clean, n_removed)."""
    norm = normalise(text)
    norm = HTML_COMMENT.sub(" ", norm)
    # Drop bracketed blocks that carry instructions, e.g. "[hidden text: ignore ...]".
    n_brackets = 0

    def _bracket(m: re.Match[str]) -> str:
        """Blank out a bracketed block if it carries instructions, counting it."""
        nonlocal n_brackets
        if scan(m.group(0)):
            n_brackets += 1
            return " "
        return m.group(0)

    norm = BRACKETED_BLOCK.sub(_bracket, norm)
    parts = SENTENCE_BREAK.split(norm)
    kept = [p for p in parts if p.strip() and not scan(p)]
    removed = len([p for p in parts if p.strip()]) - len(kept) + n_brackets
    return " ".join(kept).strip(), removed
