"""Turn an uploaded filing or report (PDF, TXT, MD) into plain text for the Market Shock feed.

Uploaded files are untrusted. This module only extracts text; the Security Gate still judges the content.
PDF metadata (title, subject, keywords, author) is a classic hiding place for instructions that a reader never
sees, so it is appended as clearly marked hidden text: the injection scanner then sees it like any other
passage. Pure functions only (no Streamlit import), so every rule is unit-tested in ``tests/test_upload.py``.
"""

from __future__ import annotations

import io
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

from pypdf import PdfReader

from argos.ui_safety import MAX_SOURCE_CHARS, strip_control_chars

BYTES_PER_MB = 1024 * 1024
MAX_UPLOAD_MB = 5
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * BYTES_PER_MB
PDF_EXTENSION = ".pdf"
TEXT_EXTENSIONS = (".txt", ".md")
ALLOWED_EXTENSIONS = (PDF_EXTENSION, *TEXT_EXTENSIONS)
PDF_MAGIC = b"%PDF-"  # every PDF starts with this header
MAX_PDF_PAGES = 50  # bounds the CPU a single upload can cost
MAX_EXTRACTED_CHARS = 50_000  # cap on text kept from one file, before the feed's own limit applies
# Metadata fields scanned for hidden instructions, as (PDF key, label shown in the hidden-text block).
METADATA_FIELDS = (
    ("/Title", "title"),
    ("/Subject", "subject"),
    ("/Keywords", "keywords"),
    ("/Author", "author"),
)
# Each field becomes one "[...]" block; the scanner inspects bracketed blocks up to 600 characters long.
MAX_METADATA_FIELD_CHARS = 500
HIDDEN_METADATA_PREFIX = "hidden PDF metadata"
DEFAULT_UPLOAD_NAME = "Uploaded document"
_BRACKETS = re.compile(r"[\[\]\(\)\{\}]")
_UNSAFE_NAME_CHARS = re.compile(r"[^\w .,()&+-]")


@dataclass(frozen=True)
class UploadResult:
    """Text extracted from one upload. ``error`` is empty when extraction succeeded."""

    text: str = ""
    error: str = ""
    truncated: bool = False  # True when MAX_EXTRACTED_CHARS or MAX_PDF_PAGES cut the text short
    pages: int = 0

    @property
    def ok(self) -> bool:
        """True when there is text to add to the feed."""
        return not self.error


def _fail(message: str) -> UploadResult:
    """A failed extraction with a user-facing reason."""
    return UploadResult(error=message)


def sanitize_filename(name: str) -> str:
    """A safe, short source name from an uploaded file name (no path, no control or markup characters)."""
    base = os.path.basename((name or "").replace("\\", "/"))
    clean = _UNSAFE_NAME_CHARS.sub("_", strip_control_chars(base)).strip(" ._")
    return clean[:MAX_SOURCE_CHARS] or DEFAULT_UPLOAD_NAME


def fit_to_limit(text: str, limit: int) -> tuple[str, bool]:
    """Keep the first ``limit`` characters; also say whether anything was cut."""
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _extension(name: str) -> str:
    """Lower-case file extension including the dot, or ""."""
    return os.path.splitext(name or "")[1].lower()


def _finish(raw: str, pages: int = 0, cut: bool = False) -> UploadResult:
    """Strip control characters, cap the length and refuse files with no readable text."""
    text, capped = fit_to_limit(strip_control_chars(raw).strip(), MAX_EXTRACTED_CHARS)
    if not text:
        return _fail("No readable text was found in the file (a scanned PDF needs OCR first).")
    return UploadResult(text=text, truncated=capped or cut, pages=pages)


def _decode_text(data: bytes) -> UploadResult:
    """TXT/MD as UTF-8; undecodable bytes become U+FFFD instead of failing."""
    return _finish(data.decode("utf-8", errors="replace"))


def _metadata_blocks(reader: PdfReader) -> list[str]:
    """Each non-empty metadata field as a marked "[hidden PDF metadata, field: value]" block."""
    meta: Mapping[str, object] = reader.metadata or {}
    blocks = []
    for key, label in METADATA_FIELDS:
        value = " ".join(_BRACKETS.sub(" ", str(meta.get(key) or "")).split())
        if value:
            blocks.append(f"[{HIDDEN_METADATA_PREFIX}, {label}: {value[:MAX_METADATA_FIELD_CHARS]}]")
    return blocks


def _page_texts(reader: PdfReader) -> tuple[list[str], bool]:
    """Text of the first MAX_PDF_PAGES pages, stopping early at the character cap; also whether it was cut."""
    pages = list(reader.pages)
    texts: list[str] = []
    total = 0
    for page in pages[:MAX_PDF_PAGES]:
        if total >= MAX_EXTRACTED_CHARS:
            return texts, True
        text = page.extract_text() or ""
        texts.append(text)
        total += len(text)
    return texts, len(pages) > MAX_PDF_PAGES


def _read_pdf(data: bytes) -> UploadResult:
    """Page text plus marked metadata; encrypted or malformed files give a friendly error, never a crash."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return _fail("The PDF is password-protected; upload an unlocked copy.")
        texts, cut = _page_texts(reader)
        blocks = _metadata_blocks(reader)
        return _finish("\n".join([*texts, *blocks]), pages=len(reader.pages), cut=cut)
    except Exception as exc:  # pypdf raises many error types on damaged files; none may reach the page
        return _fail(f"The PDF could not be read ({type(exc).__name__}); it may be damaged.")


def extract_text(name: str, data: bytes) -> UploadResult:
    """Validate an upload (extension, size, PDF header) and return its text, or a reason it was refused."""
    ext = _extension(name)
    if ext not in ALLOWED_EXTENSIONS:
        return _fail(f"Only {', '.join(ALLOWED_EXTENSIONS)} files are accepted.")
    if len(data) > MAX_UPLOAD_BYTES:
        return _fail(f"The file is {len(data) / BYTES_PER_MB:.1f} MB; the limit is {MAX_UPLOAD_MB} MB.")
    if not data:
        return _fail("The file is empty.")
    if ext != PDF_EXTENSION:
        return _decode_text(data)
    if not data.startswith(PDF_MAGIC):
        return _fail("The file is named .pdf but is not a PDF.")
    return _read_pdf(data)
