"""Three-tier offline BibTeX & bibliography extractor (.bib -> \\bibitem -> manual References)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from pylatexenc.latex2text import LatexNodes2Text

from .compilation_path import read_tex_safe
from .scanner import find_matching_env_end, is_escaped, read_balanced_group, strip_comments

_L2T = LatexNodes2Text(keep_braced_groups=False, strict_latex_spaces=True)

CITE_COMMAND_NAMES = (
    "cite",
    "Cite",
    "citet",
    "Citet",
    "citep",
    "Citep",
    "citealt",
    "Citealt",
    "citealp",
    "Citealp",
    "citeauthor",
    "Citeauthor",
    "citeyear",
    "citeyearpar",
    "citenum",
    "citen",
    "parencite",
    "Parencite",
    "textcite",
    "Textcite",
    "autocite",
    "Autocite",
    "footcite",
    "footcitetext",
    "supercite",
    "smartcite",
    "nocite",
    "cites",
    "parencites",
    "textcites",
    "autocites",
)

CITE_CMD_RE = re.compile(
    r"\\(" + "|".join(sorted(CITE_COMMAND_NAMES, key=len, reverse=True)) + r")(\*?)(?![A-Za-z])"
)

DEFAULT_BIB_STRINGS: Dict[str, str] = {
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "may": "May",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}

DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.I)
BARE_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
ARXIV_ID_RE = re.compile(
    r"(?:arXiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?",
    re.I,
)
YEAR_RE = re.compile(r"\b(19\d{2}|20[0-3]\d)\b")
URL_RE = re.compile(r"https?://[^\s{}<>\"\\]+")


@dataclass
class RawBibEntry:
    """Single extracted reference record prior to cross-version deduplication."""

    citation_key: str
    version: str
    source_tier: str  # "bib", "bibitem", or "manual_ref_section"
    entry_type: str = "misc"
    title: str = ""
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    doi: str = ""
    journal: str = ""
    url: str = ""
    arxiv_id: str = ""


@dataclass
class BibScanResult:
    """Result of scanning a version's body for bibliography commands and citations."""

    stripped_body: str
    cited_keys: Set[str] = field(default_factory=set)
    has_nocite_star: bool = False
    declared_bib_files: List[str] = field(default_factory=list)
    bibitem_blocks: List[str] = field(default_factory=list)
    manual_ref_blocks: List[str] = field(default_factory=list)


def latex_to_clean_text(raw: str) -> str:
    """Convert BibTeX/LaTeX accented and braced field strings into clean Unicode text."""
    if not raw:
        return ""
    s = raw.strip()
    if "\\" not in s:
        # Fast path (>90% of BibTeX fields & section titles): zero LaTeX macros -> skip LatexNodes2Text!
        return " ".join(s.replace("{", "").replace("}", "").replace("~", " ").split()).strip()

    s = re.sub(r"\\newblock\b", " ", s)
    s = re.sub(r"\\(?:emph|textit|textbf|textrm|textsc|textsf|texttt)\s*\{([^{}]*)\}", r"\1", s)
    # Handle common escaped symbols directly before checking if heavy pylatexenc is still needed
    s = (
        s.replace(r"\&", "&")
        .replace(r"\%", "%")
        .replace(r"\_", "_")
        .replace(r"\#", "#")
        .replace(r"\$", "$")
    )
    if "\\" not in s:
        return " ".join(s.replace("{", "").replace("}", "").replace("~", " ").split()).strip()

    try:
        decoded = _L2T.latex_to_text(s)
    except Exception:
        decoded = s
    decoded = decoded.replace("{", "").replace("}", "").replace("~", " ")
    return " ".join(decoded.split()).strip()


def normalize_doi(raw: str) -> str:
    """Normalize DOI string by stripping URL prefixes and trailing punctuation."""
    if not raw:
        return ""
    m = DOI_RE.search(raw) or BARE_DOI_RE.search(raw)
    if not m:
        return ""
    doi = m.group(1).rstrip(".,;)]}")
    return doi


def extract_arxiv_id_from_text(raw: str) -> str:
    """Extract canonical versionless arXiv identifier (e.g. `1706.03762`) if present."""
    if not raw:
        return ""
    m = ARXIV_ID_RE.search(raw)
    if m:
        return m.group(1)
    # Also check DOI 10.48550/arXiv.XXXX.XXXXX
    m_doi = re.search(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", raw, re.I)
    if m_doi:
        return m_doi.group(1)
    return ""


def parse_authors_bibtex(author_field: str) -> List[str]:
    """Split BibTeX `author` field on top-level `and` and normalize `Last, First` -> `First Last`."""
    if not author_field:
        return []
    # Split on top-level ' and ' outside braces
    parts: List[str] = []
    depth = 0
    buf: List[str] = []
    i = 0
    n = len(author_field)
    while i < n:
        ch = author_field[i]
        if ch == "{" and not is_escaped(author_field, i):
            depth += 1
            buf.append(ch)
            i += 1
        elif ch == "}" and not is_escaped(author_field, i):
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
        elif depth == 0 and re.match(r"\s+and\s+", author_field[i:], flags=re.I):
            m_and = re.match(r"\s+and\s+", author_field[i:], flags=re.I)
            assert m_and is not None
            parts.append("".join(buf))
            buf = []
            i += m_and.end()
        else:
            buf.append(ch)
            i += 1
    if buf:
        parts.append("".join(buf))

    cleaned_authors: List[str] = []
    for part in parts:
        clean = latex_to_clean_text(part).strip(" ,.;")
        if not clean or clean.lower() == "others":
            continue
        if "," in clean:
            segs = [seg.strip() for seg in clean.split(",") if seg.strip()]
            if len(segs) == 2:
                clean = f"{segs[1]} {segs[0]}".strip()
            elif len(segs) == 3:
                # von Last, Jr, First
                clean = f"{segs[2]} {segs[0]} {segs[1]}".strip()
        cleaned_authors.append(" ".join(clean.split()))
    return cleaned_authors


def scan_citations_in_text(text: str) -> Tuple[Set[str], bool]:
    """Scan all LaTeX citation commands in `text` and return `(cited_keys, has_nocite_star)`."""
    cited: Set[str] = set()
    nocite_star = False
    n = len(text)

    for match in CITE_CMD_RE.finditer(text):
        if is_escaped(text, match.start()):
            continue
        cmd_name = match.group(1).lower()
        pos = match.end()
        is_multi = cmd_name.endswith("s") and cmd_name in {
            "cites",
            "parencites",
            "textcites",
            "autocites",
        }

        while pos < n:
            # Consume up to 2 optional [...] arguments
            for _ in range(2):
                opt = read_balanced_group(
                    text, pos, "[", "]", allow_newline_before_open=False
                )
                if opt is not None:
                    pos = opt[1]
            grp = read_balanced_group(text, pos, "{", "}")
            if grp is None:
                break
            raw_keys, pos = grp
            for k in raw_keys.split(","):
                key = k.strip()
                if not key:
                    continue
                if key == "*":
                    if cmd_name == "nocite":
                        nocite_star = True
                else:
                    cited.add(key)
            if not is_multi:
                break

    return cited, nocite_star


def extract_citations_and_strip_bib_regions(body: str, preamble: str = "") -> BibScanResult:
    """Strip bibliography sections/environments from `body` while recording bib files & citations."""
    declared_bibs: List[str] = []
    for source_text in (preamble, body):
        if not source_text:
            continue
        for m_bib in re.finditer(r"\\(bibliography|addbibresource)\b", source_text):
            if is_escaped(source_text, m_bib.start()):
                continue
            pos = m_bib.end()
            opt = read_balanced_group(source_text, pos, "[", "]", allow_newline_before_open=False)
            if opt is not None:
                pos = opt[1]
            grp = read_balanced_group(source_text, pos, "{", "}")
            if grp is not None:
                for item in grp[0].split(","):
                    cleaned_item = item.strip()
                    if cleaned_item and cleaned_item not in declared_bibs:
                        declared_bibs.append(cleaned_item)

    bibitem_blocks: List[str] = []
    manual_ref_blocks: List[str] = []
    working = body

    # 1. Extract and strip \begin{thebibliography} ... \end{thebibliography} and \begin{references}
    for env_name in ("thebibliography", "references"):
        while True:
            m_env = re.search(rf"\\begin\s*\{{\s*{env_name}\s*\}}", working)
            if not m_env or is_escaped(working, m_env.start()):
                break
            end_span = find_matching_env_end(working, m_env.end(), env_name)
            if end_span is not None:
                inner = working[m_env.end() : end_span[0]]
                cut_end = end_span[1]
            else:
                inner = working[m_env.end() :]
                cut_end = len(working)
            if r"\bibitem" in inner:
                bibitem_blocks.append(inner)
            elif inner.strip():
                manual_ref_blocks.append(inner)
            working = working[: m_env.start()] + "\n" + working[cut_end:]

    # 2. Extract and strip manual \section*{References} / \section*{Bibliography}
    sec_re = re.compile(r"\\(chapter|section|subsection)\*?(?![A-Za-z])")
    next_major_re = re.compile(
        r"\\(?:part|chapter|section|appendix)\*?(?![A-Za-z])|\\begin\s*\{\s*appendices\s*\}"
    )
    ref_titles = {"references", "bibliography", "works cited", "literature cited", "reference"}

    search_pos = 0
    while True:
        m_sec = sec_re.search(working, search_pos)
        if not m_sec:
            break
        if is_escaped(working, m_sec.start()):
            search_pos = m_sec.end()
            continue
        pos = m_sec.end()
        opt = read_balanced_group(working, pos, "[", "]", allow_newline_before_open=False)
        if opt is not None:
            pos = opt[1]
        title_grp = read_balanced_group(working, pos, "{", "}")
        if title_grp is None:
            search_pos = m_sec.end()
            continue
        sec_title_clean = latex_to_clean_text(title_grp[0]).strip(" .:;-").lower()
        if sec_title_clean in ref_titles:
            next_m = next_major_re.search(working, title_grp[1])
            cut_end = next_m.start() if next_m else len(working)
            sec_content = working[title_grp[1] : cut_end]
            if r"\bibitem" in sec_content:
                bibitem_blocks.append(sec_content)
            elif sec_content.strip():
                # Strip bibliography generator commands before checking manual text
                cleaned_manual = re.sub(
                    r"\\(?:bibliography|bibliographystyle|printbibliography)\*?(\[[^\]]*\])?(\{[^{}]*\})?",
                    "",
                    sec_content,
                ).strip()
                if cleaned_manual:
                    manual_ref_blocks.append(cleaned_manual)
            working = working[: m_sec.start()] + "\n" + working[cut_end:]
            search_pos = m_sec.start()
        else:
            search_pos = title_grp[1]

    # 3. Strip standalone bibliography generation directives from body
    working = re.sub(
        r"\\(?:bibliography|bibliographystyle|addbibresource|nobibliography)\*?\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}",
        "",
        working,
    )
    working = re.sub(r"\\printbibliography\*?\s*(?:\[[^\]]*\])?", "", working)

    # 4. Scan citations on remaining document body (including figure/table captions)
    cited_keys, has_nocite_star = scan_citations_in_text(working)

    return BibScanResult(
        stripped_body=working,
        cited_keys=cited_keys,
        has_nocite_star=has_nocite_star,
        declared_bib_files=declared_bibs,
        bibitem_blocks=bibitem_blocks,
        manual_ref_blocks=manual_ref_blocks,
    )


def _read_bib_field_expr(body: str, pos: int, strings: Dict[str, str]) -> Tuple[str, int]:
    """Read a BibTeX field value expression supporting `{...}`, `"..."`, numbers, and `#` concat."""
    n = len(body)
    parts: List[str] = []
    i = pos
    while i < n:
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        ch = body[i]
        if ch == "{":
            grp = read_balanced_group(body, i, "{", "}", allow_leading_ws=False)
            if grp is None:
                # Unclosed brace tolerance: take until end of line
                eol = body.find("\n", i)
                end_i = len(body) if eol == -1 else eol
                parts.append(body[i + 1 : end_i])
                i = end_i
            else:
                parts.append(grp[0])
                i = grp[1]
        elif ch == '"':
            j = i + 1
            brace_depth = 0
            while j < n:
                c = body[j]
                if c == "{" and not is_escaped(body, j):
                    brace_depth += 1
                elif c == "}" and not is_escaped(body, j):
                    brace_depth = max(0, brace_depth - 1)
                elif c == '"' and brace_depth == 0 and not is_escaped(body, j):
                    break
                j += 1
            parts.append(body[i + 1 : j])
            i = min(n, j + 1)
        else:
            m_bare = re.match(r"[A-Za-z0-9_.:+-]+", body[i:])
            if not m_bare:
                break
            token = m_bare.group(0)
            parts.append(strings.get(token.lower(), token))
            i += m_bare.end()

        while i < n and body[i] in " \t\r\n":
            i += 1
        if i < n and body[i] == "#":
            i += 1
            continue
        break

    return "".join(parts), i


def parse_bib_text_tolerant(
    bib_text: str,
    version_str: str = "1",
    allowed_keys: Optional[Set[str]] = None,
) -> List[RawBibEntry]:
    """Fault-tolerant brace-balanced BibTeX parser supporting `@STRING` and malformed neighbors."""
    if not bib_text:
        return []

    # Strip % comments outside braces safely (lines starting with %)
    cleaned_lines = [
        line for line in bib_text.replace("\r\n", "\n").split("\n") if not line.lstrip().startswith("%")
    ]
    text = "\n".join(cleaned_lines)

    strings = dict(DEFAULT_BIB_STRINGS)
    entries: List[RawBibEntry] = []

    at_re = re.compile(r"@\s*([A-Za-z]+)\s*([{(])")
    cursor = 0
    for match in at_re.finditer(text):
        if match.start() < cursor:
            continue
        etype = match.group(1).lower()
        open_ch = match.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        grp = read_balanced_group(text, match.end() - 1, open_ch, close_ch, allow_leading_ws=False)
        if grp is not None:
            inner, cursor = grp
        else:
            # Malformed unclosed entry: recover up to next top-level @entry
            nxt = at_re.search(text, match.end())
            inner = text[match.end() : (nxt.start() if nxt else len(text))]
            cursor = nxt.start() if nxt else len(text)

        if etype in {"comment", "preamble"}:
            continue

        if etype == "string":
            m_eq = re.match(r"\s*([A-Za-z0-9_.:+-]+)\s*=\s*", inner)
            if m_eq:
                val, _ = _read_bib_field_expr(inner, m_eq.end(), strings)
                strings[m_eq.group(1).lower()] = val
            continue

        comma_idx = inner.find(",")
        if comma_idx == -1:
            continue
        key = inner[:comma_idx].strip()
        if not key or any(c.isspace() for c in key):
            continue
        if allowed_keys is not None and key not in allowed_keys:
            continue

        fields_body = inner[comma_idx + 1 :]
        fields: Dict[str, str] = {}
        fpos = 0
        fn = len(fields_body)
        field_name_re = re.compile(r"[\s,]*([A-Za-z0-9_.:+-]+)\s*=\s*")
        while fpos < fn:
            m_fn = field_name_re.match(fields_body, fpos)
            if not m_fn:
                next_comma = fields_body.find(",", fpos + 1)
                if next_comma == -1:
                    break
                fpos = next_comma + 1
                continue
            fname = m_fn.group(1).lower()
            fval, next_pos = _read_bib_field_expr(fields_body, m_fn.end(), strings)
            fields[fname] = fval.strip()
            fpos = max(next_pos, m_fn.end() + 1)

        title = latex_to_clean_text(fields.get("title", ""))
        authors = parse_authors_bibtex(fields.get("author", ""))
        year_val: Optional[int] = None
        for yfield in ("year", "date"):
            if fields.get(yfield):
                ym = YEAR_RE.search(fields[yfield])
                if ym:
                    year_val = int(ym.group(1))
                    break

        doi = normalize_doi(fields.get("doi", ""))
        if not doi and fields.get("url"):
            doi = normalize_doi(fields["url"])

        journal = latex_to_clean_text(
            fields.get("journal")
            or fields.get("journaltitle")
            or fields.get("booktitle")
            or fields.get("school")
            or fields.get("publisher")
            or ""
        )
        url = fields.get("url", "").strip()
        if url.startswith("\\url{") and url.endswith("}"):
            url = url[5:-1].strip()

        arxiv_id = ""
        for cand_f in ("eprint", "arxivid", "url", "journal", "note", "howpublished", "doi"):
            if fields.get(cand_f):
                raw_cand = fields[cand_f].strip()
                if cand_f in {"eprint", "arxivid"} and re.match(
                    r"^(?:\d{4}\.\d{4,5}|[a-z\-]+/\d{7})(?:v\d+)?$", raw_cand, re.I
                ):
                    arxiv_id = re.sub(r"v\d+$", "", raw_cand, flags=re.I)
                    break
                found_aid = extract_arxiv_id_from_text(raw_cand)
                if found_aid:
                    arxiv_id = found_aid
                    break

        entries.append(
            RawBibEntry(
                citation_key=key,
                version=version_str,
                source_tier="bib",
                entry_type=etype,
                title=title,
                authors=authors,
                year=year_val,
                doi=doi,
                journal=journal,
                url=url,
                arxiv_id=arxiv_id,
            )
        )

    return entries


def _split_bibitem_authors(raw_authors: str) -> List[str]:
    """Parse author names from unstructured `\\bibitem` author segment."""
    clean = latex_to_clean_text(raw_authors).strip(" ,.;:()")
    if not clean:
        return []
    clean = re.sub(r"\bet\s+al\.?", "", clean, flags=re.I).strip(" ,.;")
    # Split on ', and ', ' and ', '&', or ',' (when not 'Last, F.')
    chunks = re.split(r"\s+(?:and|&)\s+|;\s*", clean)
    result: List[str] = []
    for chunk in chunks:
        subparts = [p.strip() for p in chunk.split(",") if p.strip()]
        if not subparts:
            continue
        # Check if comma is separating multiple "F. Last" authors vs single "Last, F."
        if len(subparts) >= 2 and all(len(sp.split()) >= 2 for sp in subparts):
            result.extend(subparts)
        elif len(subparts) == 2 and re.match(r"^[A-Z]\.?(\s*[A-Z]\.?)*$", subparts[1]):
            result.append(f"{subparts[1]} {subparts[0]}".strip())
        else:
            result.extend(subparts)
    return [a for a in result if a and len(a) > 1 and not a.isdigit()]


def parse_bibitem_entry(key: str, raw_body: str, opt_label: str = "", version_str: str = "1") -> RawBibEntry:
    """Convert a single `\\bibitem[opt]{key} ...` text block into a structured `RawBibEntry`."""
    # Extract URL, DOI, arXiv ID before stripping LaTeX wrappers
    url = ""
    m_url_cmd = re.search(r"\\url\s*\{([^{}]+)\}", raw_body)
    if m_url_cmd:
        url = m_url_cmd.group(1).strip()
    else:
        m_href = re.search(r"\\href\s*\{([^{}]+)\}", raw_body)
        if m_href:
            url = m_href.group(1).strip()
        else:
            m_bare_url = URL_RE.search(raw_body)
            if m_bare_url:
                url = m_bare_url.group(0).rstrip(".,;)]}")

    doi = normalize_doi(raw_body) or normalize_doi(url)
    arxiv_id = extract_arxiv_id_from_text(raw_body) or extract_arxiv_id_from_text(url)

    years = [int(m.group(1)) for m in YEAR_RE.finditer(raw_body)]
    if not years and opt_label:
        years = [int(m.group(1)) for m in YEAR_RE.finditer(opt_label)]
    year_val = years[-1] if years else None

    authors: List[str] = []
    title = ""
    journal = ""

    # Strategy 1: \newblock delimiter (standard BibTeX-generated \bibitem format)
    if r"\newblock" in raw_body:
        blocks = [b.strip() for b in re.split(r"\\newblock\b", raw_body) if b.strip()]
        if len(blocks) >= 2:
            authors = _split_bibitem_authors(blocks[0])
            title = latex_to_clean_text(blocks[1]).strip(" .,\"'“”")
            if len(blocks) >= 3:
                journal = latex_to_clean_text(" ".join(blocks[2:])).strip(" .,")
        elif len(blocks) == 1:
            title = latex_to_clean_text(blocks[0]).strip(" .,")
    else:
        # Strategy 2: Quoted title ("...", ``...'', “...”)
        m_quote = re.search(r"(?:``|\"|“)([^\"”']{6,}?)(?:''|\"|”)", raw_body, re.DOTALL)
        if m_quote:
            authors = _split_bibitem_authors(raw_body[: m_quote.start()])
            title = latex_to_clean_text(m_quote.group(1)).strip(" .,")
            journal = latex_to_clean_text(raw_body[m_quote.end() :]).strip(" .,;:")
        else:
            # Strategy 3: \emph{...} or \textit{...} used for title or venue
            # Protect initials like "A. B. Smith" before splitting clauses on period
            cleaned = latex_to_clean_text(raw_body)
            protected = re.sub(r"\b([A-Z])\.\s+", r"\1<DOT> ", cleaned)
            clauses = [
                c.replace("<DOT>", ".").strip(" ,;:")
                for c in re.split(r"\.\s+", protected)
                if c.strip()
            ]
            if len(clauses) >= 3:
                authors = _split_bibitem_authors(clauses[0])
                title = clauses[1].strip(" .")
                journal = ". ".join(clauses[2:]).strip(" .")
            elif len(clauses) == 2:
                authors = _split_bibitem_authors(clauses[0])
                title = clauses[1].strip(" .")
            elif len(clauses) == 1:
                title = clauses[0].strip(" .")

    # Clean year/DOI noise out of journal if needed, but keep genuine journal name
    entry_type = "article" if journal else ("misc" if arxiv_id else "article")
    if journal and any(
        kw in journal.lower() for kw in ("proceedings", "conference", "workshop", "symposium", "neurips", "icml", "iclr", "cvpr", "acl", "emnlp")
    ):
        entry_type = "inproceedings"

    return RawBibEntry(
        citation_key=key.strip(),
        version=version_str,
        source_tier="bibitem",
        entry_type=entry_type,
        title=title,
        authors=authors,
        year=year_val,
        doi=doi,
        journal=journal,
        url=url,
        arxiv_id=arxiv_id,
    )


def parse_bibitem_blocks(blocks: List[str], version_str: str = "1") -> List[RawBibEntry]:
    """Extract all `\\bibitem` entries from `thebibliography` blocks."""
    entries: List[RawBibEntry] = []
    bibitem_re = re.compile(r"\\bibitem\b")
    for raw_block in blocks:
        clean_block = strip_comments(raw_block)
        starts: List[Tuple[int, int, str, str]] = []
        for match in bibitem_re.finditer(clean_block):
            if is_escaped(clean_block, match.start()):
                continue
            pos = match.end()
            opt_label = ""
            opt = read_balanced_group(clean_block, pos, "[", "]", allow_newline_before_open=False)
            if opt is not None:
                opt_label, pos = opt
            key_grp = read_balanced_group(clean_block, pos, "{", "}")
            if key_grp is None:
                continue
            key, end_key_pos = key_grp
            if key.strip():
                starts.append((match.start(), end_key_pos, key.strip(), opt_label.strip()))

        for idx, (_, body_start, key, opt_label) in enumerate(starts):
            body_end = starts[idx + 1][0] if idx + 1 < len(starts) else len(clean_block)
            item_body = clean_block[body_start:body_end].strip()
            entries.append(parse_bibitem_entry(key, item_body, opt_label=opt_label, version_str=version_str))
    return entries


def parse_manual_reference_blocks(blocks: List[str], version_str: str = "1") -> List[RawBibEntry]:
    """Tier-3 fallback parser for handwritten `\\section*{References}` without `.bib` or `\\bibitem`."""
    entries: List[RawBibEntry] = []
    seq = 0
    for block in blocks:
        clean = re.sub(r"\\(?:begin|end)\s*\{\s*(?:itemize|enumerate|description)\s*\}", "", block)
        if r"\item" in clean:
            parts = [p.strip() for p in re.split(r"\\item(?:\s*\[[^\]]*\])?", clean) if p.strip()]
        else:
            parts = [p.strip() for p in re.split(r"\n\s*\n+", clean) if p.strip()]
        for part in parts:
            if len(latex_to_clean_text(part)) < 12:
                continue
            seq += 1
            m_bracket = re.match(r"^\s*\[([A-Za-z0-9_+-]+)\]\s*(.+)$", part, flags=re.DOTALL)
            if m_bracket:
                key = f"ref_{m_bracket.group(1)}"
                body = m_bracket.group(2)
            else:
                key = f"manual_ref_{seq}"
                body = part
            entry = parse_bibitem_entry(key, body, version_str=version_str)
            entry.source_tier = "manual_ref_section"
            entry.entry_type = "misc"
            entries.append(entry)
    return entries


def extract_version_references(
    version_dir: Path,
    version_str: str,
    scan_result: BibScanResult,
    all_cited_keys_across_versions: Set[str],
    any_nocite_star: bool = False,
) -> Tuple[List[RawBibEntry], Dict[str, int]]:
    """Extract references for one version across all 3 tiers, pruning uncited master `.bib` dumps."""
    stats = {
        "bib_files_read": 0,
        "tier1_bib_raw": 0,
        "uncited_bib_pruned": 0,
        "tier2_bibitem": 0,
        "tier3_manual": 0,
    }
    collected: List[RawBibEntry] = []

    if version_dir.is_dir():
        vroot = version_dir.resolve()
        all_bib_files = sorted(
            (p.resolve() for p in version_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".bib"),
            key=lambda p: p.relative_to(vroot).as_posix(),
        )
        selected_bibs: List[Path] = []
        if scan_result.declared_bib_files:
            for decl in scan_result.declared_bib_files:
                cands = [version_dir / decl]
                if not decl.lower().endswith(".bib"):
                    cands.append(version_dir / f"{decl}.bib")
                for cand in cands:
                    try:
                        res = cand.resolve()
                    except OSError:
                        continue
                    if res.is_relative_to(vroot) and res.is_file() and res not in selected_bibs:
                        selected_bibs.append(res)
                        break
            # Fallback by stem match inside subdirectories if author wrote \bibliography{refs}
            if not selected_bibs:
                wanted_stems = {Path(d).stem.lower() for d in scan_result.declared_bib_files}
                selected_bibs = [bf for bf in all_bib_files if bf.stem.lower() in wanted_stems]

        # Only fallback to all .bib files if no \bibliography command was found AND no \bibitem blocks exist
        if not selected_bibs and not scan_result.declared_bib_files and not scan_result.bibitem_blocks:
            selected_bibs = all_bib_files

        bib_entries: List[RawBibEntry] = []
        raw_total = 0
        # Fast pre-scan of keys if we can filter uncited entries upfront
        use_filter: Optional[Set[str]] = None
        if not any_nocite_star and all_cited_keys_across_versions:
            raw_texts = [read_tex_safe(bf)[0] for bf in selected_bibs]
            stats["bib_files_read"] += len(selected_bibs)
            all_keys_in_bibs = set(
                re.findall(r"@\s*[A-Za-z]+\s*[{(]\s*([^,\s]+)\s*,", "\n".join(raw_texts))
            ) - {"comment", "preamble", "string"}
            raw_total = len(all_keys_in_bibs)
            if all_keys_in_bibs & all_cited_keys_across_versions:
                use_filter = all_cited_keys_across_versions
            for raw_bib in raw_texts:
                bib_entries.extend(
                    parse_bib_text_tolerant(raw_bib, version_str=version_str, allowed_keys=use_filter)
                )
        else:
            for bf in selected_bibs:
                raw_bib, _ = read_tex_safe(bf)
                stats["bib_files_read"] += 1
                bib_entries.extend(parse_bib_text_tolerant(raw_bib, version_str=version_str))
            raw_total = len(bib_entries)

        stats["tier1_bib_raw"] = max(raw_total, len(bib_entries))
        if use_filter is not None:
            stats["uncited_bib_pruned"] = max(0, stats["tier1_bib_raw"] - len(bib_entries))
        collected.extend(bib_entries)

    if scan_result.bibitem_blocks:
        b_items = parse_bibitem_blocks(scan_result.bibitem_blocks, version_str=version_str)
        stats["tier2_bibitem"] = len(b_items)
        collected.extend(b_items)

    if not collected and scan_result.manual_ref_blocks:
        m_items = parse_manual_reference_blocks(scan_result.manual_ref_blocks, version_str=version_str)
        stats["tier3_manual"] = len(m_items)
        collected.extend(m_items)

    return collected, stats
