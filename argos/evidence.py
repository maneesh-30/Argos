"""The Mailroom: split every document into addressable passages so claims can cite them."""
from __future__ import annotations

import re

from .models import Document, Passage

SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(₹])")
PASSAGE_MAX_CHARS = 320   # small enough that a citation points at a specific claim


def split_sentences(text: str) -> list[str]:
    """Split on sentence-ending punctuation followed by a capital, digit, quote or rupee sign."""
    return [s.strip() for s in SENT_RE.split(text.strip()) if s.strip()]


def chunk(doc: Document, max_chars: int = PASSAGE_MAX_CHARS) -> Document:
    """Fill doc.passages. Passage ids look like 'news-3f2a9c1d#p0'."""
    passages, buf = [], ""
    for sent in split_sentences(doc.text):
        if buf and len(buf) + len(sent) > max_chars:
            passages.append(buf)
            buf = sent
        else:
            buf = f"{buf} {sent}".strip()
    if buf:
        passages.append(buf)
    doc.passages = [Passage(f"{doc.id}#p{i}", doc.id, p) for i, p in enumerate(passages)]
    return doc


class EvidenceStore:
    """All documents and passages of one analysis run, addressable by id."""

    def __init__(self, docs: list[Document]) -> None:
        """Split every document into passages once, so ids are stable for the whole run."""
        self.docs = {d.id: chunk(d) for d in docs}
        self.passages = {p.id: p for d in self.docs.values() for p in d.passages}

    def passage(self, pid: str) -> Passage | None:
        """The passage with this id, or None."""
        return self.passages.get(pid)

    def doc(self, did: str) -> Document | None:
        """The document with this id, or None."""
        return self.docs.get(did)
