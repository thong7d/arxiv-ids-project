"""Text cleaning, normalization, and identifier extraction for Milestone 3 matching."""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, List, Optional

from ..discovery import to_arxiv_id

ACADEMIC_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "using",
        "via",
        "with",
        "toward",
        "towards",
        "based",
    }
)

_LATEX_SYMBOL_ACCENT_RE = re.compile(r"\\[\"'`^~=.]\{?([A-Za-z])\}?")
_LATEX_LETTER_ACCENT_RE = re.compile(r"\\[uvHcdbk]\{([A-Za-z])\}")
_LATEX_CMD_WITH_ARG_RE = re.compile(r"\\[A-Za-z]+\*?\{([^{}]*)\}")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+\*?")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.I)
_NEW_ARXIV_RE = re.compile(
    r"(?:arxiv\s*[:/]\s*|arxiv\.org/(?:abs|pdf)/)?(\d{4}\.\d{4,5})(?:v\d+)?\b",
    re.I,
)
_OLD_ARXIV_RE = re.compile(
    r"(?:arxiv\s*[:/]\s*|arxiv\.org/(?:abs|pdf)/)?([a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?\b",
    re.I,
)

_SURNAME_PARTICLES = frozenset(
    {"da", "de", "del", "della", "di", "du", "la", "le", "van", "von", "der", "den", "ter"}
)


def strip_latex(text: str) -> str:
    """Remove common LaTeX formatting commands, braces, and accents."""
    if not text:
        return ""
    s = str(text)
    s = s.replace("~", " ")
    s = _LATEX_SYMBOL_ACCENT_RE.sub(r"\1", s)
    s = _LATEX_LETTER_ACCENT_RE.sub(r"\1", s)
    # Unwrap simple commands like \textbf{...}, \emph{...}, \textit{...} (up to 3 levels)
    for _ in range(3):
        updated = _LATEX_CMD_WITH_ARG_RE.sub(r"\1", s)
        if updated == s:
            break
        s = updated
    s = _LATEX_CMD_RE.sub(" ", s)
    s = s.replace("{", "").replace("}", "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.split())


def clean_title(text: str) -> str:
    """Lowercase, strip LaTeX/punctuation, and collapse whitespace."""
    if not text:
        return ""
    stripped = strip_latex(text).lower()
    cleaned = _NON_ALNUM_RE.sub(" ", stripped)
    return " ".join(cleaned.split())


def tokenize_title(text: str, drop_stopwords: bool = True) -> List[str]:
    """Tokenize a cleaned title into word tokens."""
    cleaned = clean_title(text)
    if not cleaned:
        return []
    tokens = cleaned.split()
    if drop_stopwords:
        filtered = [t for t in tokens if t not in ACADEMIC_STOPWORDS]
        if filtered:
            return filtered
    return tokens


def clean_title_no_stopwords(text: str) -> str:
    """Return cleaned title with academic stopwords removed."""
    return " ".join(tokenize_title(text, drop_stopwords=True))


def extract_surname(author: str) -> str:
    """Extract normalized lowercase surname from an author string."""
    if not author:
        return ""
    s = strip_latex(author).strip()
    if not s:
        return ""
    if "," in s:
        # "Last, First Middle"
        last_part = s.split(",", 1)[0].strip()
        tokens = _NON_ALNUM_RE.sub(" ", last_part.lower()).split()
        return " ".join(tokens)
    tokens = _NON_ALNUM_RE.sub(" ", s.lower()).split()
    if not tokens:
        return ""
    # Drop trailing generational suffixes
    if len(tokens) > 1 and tokens[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        tokens = tokens[:-1]
    if len(tokens) >= 2 and tokens[-2] in _SURNAME_PARTICLES:
        return f"{tokens[-2]} {tokens[-1]}"
    return tokens[-1]


def extract_surnames(authors: Iterable[str]) -> List[str]:
    """Extract ordered non-empty normalized surnames from a list of author strings."""
    result: List[str] = []
    for author in authors or []:
        if not author:
            continue
        # Handle occasional "A and B" inside a single string
        parts = re.split(r"\s+and\s+", str(author), flags=re.I)
        for part in parts:
            surname = extract_surname(part)
            if surname:
                result.append(surname)
    return result


def normalize_doi(doi: Optional[str]) -> str:
    """Normalize a DOI string to lowercase canonical form without URL prefixes."""
    if not doi:
        return ""
    s = str(doi).strip()
    match = _DOI_RE.search(s)
    if not match:
        return ""
    return match.group(1).rstrip(".,;)").lower()


def extract_arxiv_id(*texts: Optional[str]) -> str:
    """Extract canonical arXiv ID (without version suffix) from one or more strings."""
    for text in texts:
        if not text:
            continue
        s = str(text).strip()
        if not s:
            continue
        m_new = _NEW_ARXIV_RE.search(s)
        if m_new:
            return to_arxiv_id(m_new.group(1).lower())
        m_old = _OLD_ARXIV_RE.search(s)
        if m_old:
            return to_arxiv_id(m_old.group(1).lower())
    return ""


def extract_year(year: Optional[int] = None, date_str: Optional[str] = None) -> Optional[int]:
    """Extract 4-digit publication year from integer year or ISO date string."""
    if year is not None:
        try:
            y = int(year)
            if 1900 <= y <= 2100:
                return y
        except (TypeError, ValueError):
            pass
    if date_str:
        m = _YEAR_RE.search(str(date_str))
        if m:
            y = int(m.group(1))
            if 1900 <= y <= 2100:
                return y
    return None
