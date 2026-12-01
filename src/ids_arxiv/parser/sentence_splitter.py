"""Placeholder-shielded sentence splitter protecting inline math, citations, refs, and abbreviations."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .bib_extractor import CITE_CMD_RE
from .normalizer import (
    ESC_DOLLAR_TOKEN,
    clean_prose_latex,
    normalize_inline_math,
    rewrite_citations_in_text,
)
from .scanner import is_escaped, read_balanced_group

DOT_SHIELD = "\x00DOT\x00"
LEAF_TOKEN_RE = re.compile(r"\x00LEAF_(\d+)_\x00")

ABBREVIATIONS = (
    "e.g.",
    "i.e.",
    "et al.",
    "cf.",
    "vs.",
    "w.r.t.",
    "a.k.a.",
    "resp.",
    "approx.",
    "ca.",
    "viz.",
    "etc.",
    "fig.",
    "figs.",
    "tab.",
    "tabs.",
    "eq.",
    "eqs.",
    "sec.",
    "secs.",
    "subsec.",
    "ch.",
    "chap.",
    "app.",
    "alg.",
    "algs.",
    "thm.",
    "thms.",
    "lem.",
    "lems.",
    "prop.",
    "props.",
    "cor.",
    "def.",
    "defs.",
    "rem.",
    "ex.",
    "assump.",
    "vol.",
    "vols.",
    "no.",
    "nos.",
    "pp.",
    "p.",
    "dr.",
    "prof.",
    "mr.",
    "mrs.",
    "ms.",
    "jr.",
    "sr.",
    "st.",
    "inc.",
    "ltd.",
    "co.",
)

ABBREV_COMBINED_RE = re.compile(
    r"(?<![A-Za-z])(?:"
    + "|".join(re.escape(abbr) for abbr in sorted(ABBREVIATIONS, key=len, reverse=True))
    + r")(?=\s|$|[,;:)\]])",
    re.I,
)

REF_CMD_RE = re.compile(r"\\(?:eqref|autoref|cref|Cref|ref|pageref)\*?(?![A-Za-z])")
URL_HREF_RE = re.compile(r"\\(url|href)(?![A-Za-z])")


def _extract_footnotes(text: str) -> Tuple[str, List[str]]:
    """Detach `\\footnote{...}` from inline prose so footnote periods never split the host sentence."""
    fn_re = re.compile(r"\\footnote\*?(?![A-Za-z])")
    footnotes: List[str] = []
    pieces: List[str] = []
    cursor = 0
    for match in fn_re.finditer(text):
        if match.start() < cursor or is_escaped(text, match.start()):
            continue
        pos = match.end()
        opt = read_balanced_group(text, pos, "[", "]", allow_newline_before_open=False)
        if opt is not None:
            pos = opt[1]
        grp = read_balanced_group(text, pos, "{", "}")
        if grp is None:
            continue
        fn_body, end_pos = grp
        if fn_body.strip():
            footnotes.append(fn_body.strip())
        pieces.append(text[cursor : match.start()])
        cursor = end_pos
    pieces.append(text[cursor:])
    return "".join(pieces), footnotes


def _mask_protected_spans(text: str) -> Tuple[str, List[str]]:
    """Replace inline math `$...$`, citations, cross-references, and URLs with dot-free tokens."""
    bank: List[str] = []

    def _store(val: str) -> str:
        idx = len(bank)
        bank.append(val)
        return f"__PH{idx}X__"

    # 1. Protect escaped \$ first, then mask $...$
    chars: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "$" and is_escaped(text, i):
            chars.pop()
            chars.append(ESC_DOLLAR_TOKEN)
            i += 1
        else:
            chars.append(text[i])
            i += 1
    s = "".join(chars)
    s = re.sub(
        r"(?<!\$)\$(?!\$)(?:(?!\n\s*\n)[^$]){1,2000}?(?<!\$)\$(?!\$)",
        lambda m: _store(m.group(0)),
        s,
    )
    s = s.replace(ESC_DOLLAR_TOKEN, r"\$")

    # 2. Mask \cite... commands (with optional [...] and {...})
    pieces: List[str] = []
    cursor = 0
    for match in CITE_CMD_RE.finditer(s):
        if match.start() < cursor or is_escaped(s, match.start()):
            continue
        cmd_lower = match.group(1).lower()
        is_multi = cmd_lower in {"cites", "parencites", "textcites", "autocites"}
        pos = match.end()
        got_grp = False
        while pos < len(s):
            for _ in range(2):
                opt = read_balanced_group(s, pos, "[", "]", allow_newline_before_open=False)
                if opt is not None:
                    pos = opt[1]
            grp = read_balanced_group(s, pos, "{", "}")
            if grp is None:
                break
            got_grp = True
            pos = grp[1]
            if not is_multi:
                break
        if not got_grp:
            continue
        pieces.append(s[cursor : match.start()])
        pieces.append(_store(s[match.start() : pos]))
        cursor = pos
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # 3. Mask \ref, \eqref, \autoref, \cref
    pieces = []
    cursor = 0
    for match in REF_CMD_RE.finditer(s):
        if match.start() < cursor or is_escaped(s, match.start()):
            continue
        grp = read_balanced_group(s, match.end(), "{", "}")
        if grp is None:
            continue
        pieces.append(s[cursor : match.start()])
        pieces.append(_store(s[match.start() : grp[1]]))
        cursor = grp[1]
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # 4. Mask \url{...} and unwrap/mask \href{url}{anchor}
    pieces = []
    cursor = 0
    for match in URL_HREF_RE.finditer(s):
        if match.start() < cursor or is_escaped(s, match.start()):
            continue
        cmd = match.group(1)
        grp1 = read_balanced_group(s, match.end(), "{", "}")
        if grp1 is None:
            continue
        end_pos = grp1[1]
        if cmd == "href":
            grp2 = read_balanced_group(s, end_pos, "{", "}")
            if grp2 is not None:
                pieces.append(s[cursor : match.start()])
                pieces.append(grp2[0])
                cursor = grp2[1]
                continue
        pieces.append(s[cursor : match.start()])
        pieces.append(_store(s[match.start() : end_pos]))
        cursor = end_pos
    pieces.append(s[cursor:])
    s = "".join(pieces)

    return s, bank


def _split_paragraph_sentences(paragraph: str) -> List[str]:
    """Split a cleaned, placeholder-masked paragraph into sentences safely."""
    s = " ".join(paragraph.split()).strip()
    if not s:
        return []

    # Shield ellipsis ...
    s = s.replace("...", f"{DOT_SHIELD}{DOT_SHIELD}{DOT_SHIELD}")
    # Shield decimal numbers e.g. 3.14, 99.5
    s = re.sub(r"(\d)\.(\d)", rf"\1{DOT_SHIELD}\2", s)
    # Shield known abbreviations in a single compiled regex pass
    s = ABBREV_COMBINED_RE.sub(lambda m: m.group(0).replace(".", DOT_SHIELD), s)
    # Shield single uppercase author initials e.g. "A. Turing", "J. R. Smith"
    s = re.sub(r"\b([A-Z])\.(?=\s+[A-Z])", rf"\1{DOT_SHIELD}", s)

    # Split after sentence-ending '.', '?', or '!' (plus optional closing quote/paren/bracket)
    # followed by whitespace and start of next sentence (uppercase, digit, quote/paren, placeholder, or backslash)
    s_marked = re.sub(
        r"([.?!]['\"\)\]]?)\s+(?=[A-Z0-9\"'(\[\\]|__PH\d+X__)",
        r"\1\n",
        s,
    )
    sentences: List[str] = []
    for raw_sent in s_marked.split("\n"):
        restored = raw_sent.replace(DOT_SHIELD, ".").strip()
        if restored:
            sentences.append(restored)
    return sentences


def split_segment_to_leaves(
    raw_segment: str,
    version_str: str,
    ver_key_map: Dict[Tuple[str, str], str],
    fallback_key_map: Dict[str, str],
) -> Tuple[List[Tuple[str, str, List[str]]], int]:
    """Convert a mixed prose + `\\x00LEAF_id_\\x00` segment into ordered leaf items.

    Returns `(items, rewritten_cite_count)`, where each item is either:
    - `("leaf_ref", leaf_idx_str, [])` for pre-extracted `figure`/`formula` blocks, or
    - `("sentence", cleaned_sentence_str, canonical_cited_keys)` for prose sentences.
    """
    if not raw_segment or not raw_segment.strip():
        return [], 0

    total_rewrites = 0
    results: List[Tuple[str, str, List[str]]] = []

    # Split around pre-extracted block leaves (\x00LEAF_12_\x00) to preserve exact reading order
    cursor = 0
    chunks: List[Tuple[str, str]] = []
    for match in LEAF_TOKEN_RE.finditer(raw_segment):
        if match.start() > cursor:
            chunks.append(("prose", raw_segment[cursor : match.start()]))
        chunks.append(("leaf_ref", match.group(1)))
        cursor = match.end()
    if cursor < len(raw_segment):
        chunks.append(("prose", raw_segment[cursor:]))

    def _process_prose_text(prose: str) -> None:
        nonlocal total_rewrites
        if not prose or not prose.strip():
            return
        host_text, footnotes = _extract_footnotes(prose)
        for text_piece in [host_text, *footnotes]:
            if not text_piece.strip():
                continue
            norm_math = normalize_inline_math(text_piece)
            masked, bank = _mask_protected_spans(norm_math)
            cleaned = clean_prose_latex(masked)
            # Split by blank-line paragraph boundaries first
            for para in re.split(r"\n\s*\n+", cleaned):
                for sent in _split_paragraph_sentences(para):
                    # Restore placeholders
                    unmasked = sent
                    for idx, orig in enumerate(bank):
                        unmasked = unmasked.replace(f"__PH{idx}X__", orig)
                    rewritten, r_cnt, cited_used = rewrite_citations_in_text(
                        unmasked, version_str, ver_key_map, fallback_key_map
                    )
                    total_rewrites += r_cnt
                    final_sent = " ".join(rewritten.split()).strip()
                    # Drop degenerate fragments with no alphanumeric or math content
                    if not final_sent or not re.search(r"[A-Za-z0-9$]", final_sent):
                        continue
                    results.append(("sentence", final_sent, cited_used))

    for kind, payload in chunks:
        if kind == "leaf_ref":
            results.append(("leaf_ref", payload, []))
        else:
            _process_prose_text(payload)

    return results, total_rewrites
