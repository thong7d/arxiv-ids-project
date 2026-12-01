"""LaTeX layout cleanup, unified inline/block math normalization, and `\\cite{}` key rewriting."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .bib_extractor import CITE_CMD_RE
from .scanner import is_escaped, read_balanced_group

ESC_DOLLAR_TOKEN = "\x00ESCDOLLAR\x00"

MULTILINE_ALIGN_ENVS = frozenset(
    {"align", "align*", "eqnarray", "eqnarray*", "flalign", "flalign*", "alignat", "alignat*"}
)
MULTILINE_GATHER_ENVS = frozenset({"gather", "gather*", "multline", "multline*"})

ZERO_ARG_LAYOUT_CMDS = (
    "centering",
    "raggedright",
    "raggedleft",
    "noindent",
    "indent",
    "newpage",
    "clearpage",
    "cleardoublepage",
    "pagebreak",
    "nopagebreak",
    "linebreak",
    "nolinebreak",
    "allowbreak",
    "hfill",
    "vfill",
    "smallskip",
    "medskip",
    "bigskip",
    "sloppy",
    "fussy",
    "maketitle",
    "tableofcontents",
    "listoffigures",
    "listoftables",
    "toprule",
    "midrule",
    "bottomrule",
    "hline",
    "normalfont",
    "footnotesize",
    "scriptsize",
    "tiny",
    "small",
    "normalsize",
    "large",
    "Large",
    "LARGE",
    "huge",
    "Huge",
)

ZERO_ARG_RE = re.compile(
    r"\\(?:" + "|".join(sorted(ZERO_ARG_LAYOUT_CMDS, key=len, reverse=True)) + r")\*?(?![A-Za-z])"
)

DROP_WITH_ONE_ARG_CMDS = (
    "vspace",
    "hspace",
    "pagenumbering",
    "thispagestyle",
    "pagestyle",
    "bibliographystyle",
    "label",
    "phantom",
    "hphantom",
    "vphantom",
    "cline",
    "cmidrule",
)

DROP_ONE_ARG_RE = re.compile(
    r"\\(?:" + "|".join(sorted(DROP_WITH_ONE_ARG_CMDS, key=len, reverse=True)) + r")\*?(?![A-Za-z])"
)

DROP_TWO_ARGS_RE = re.compile(r"\\(?:setlength|addtolength)\*?(?![A-Za-z])")

UNWRAP_TEXT_CMDS = (
    "textbf",
    "textit",
    "emph",
    "underline",
    "textrm",
    "textsf",
    "texttt",
    "textsc",
    "textsl",
    "textup",
    "textnormal",
    "mbox",
    "hbox",
)

UNWRAP_TEXT_RE = re.compile(
    r"\\(?:" + "|".join(sorted(UNWRAP_TEXT_CMDS, key=len, reverse=True)) + r")(?![A-Za-z])"
)

LEGACY_FONT_SWITCH_RE = re.compile(
    r"\{\s*\\(?:bf|it|em|rm|sf|tt|sc|sl|cal)\b\s*([^{}]*)\}"
)


def rewrite_citations_in_text(
    text: str,
    version_str: str,
    ver_key_map: Dict[Tuple[str, str], str],
    fallback_key_map: Dict[str, str],
) -> Tuple[str, int, List[str]]:
    """Rewrite all `\\cite...{k1, k2}` commands to canonical keys, deduplicating merged keys."""
    if not text:
        return "", 0, []

    rewritten_count = 0
    canonical_used: List[str] = []
    pieces: List[str] = []
    cursor = 0
    n = len(text)

    for match in CITE_CMD_RE.finditer(text):
        if match.start() < cursor or is_escaped(text, match.start()):
            continue
        cmd_name = match.group(1)
        star = match.group(2) or ""
        is_nocite = cmd_name.lower() == "nocite"
        is_multi = cmd_name.lower() in {"cites", "parencites", "textcites", "autocites"}

        pos = match.end()
        rebuilt_parts: List[str] = [f"\\{cmd_name}{star}"]
        matched_any_group = False

        while pos < n:
            for _ in range(2):
                opt = read_balanced_group(text, pos, "[", "]", allow_newline_before_open=False)
                if opt is not None:
                    rebuilt_parts.append(f"[{opt[0]}]")
                    pos = opt[1]
            grp = read_balanced_group(text, pos, "{", "}")
            if grp is None:
                break
            matched_any_group = True
            raw_keys, pos = grp
            new_keys: List[str] = []
            for raw_k in raw_keys.split(","):
                k = raw_k.strip()
                if not k:
                    continue
                if k == "*":
                    new_keys.append("*")
                    continue
                mapped = ver_key_map.get((str(version_str), k)) or fallback_key_map.get(k, k)
                if mapped != k:
                    rewritten_count += 1
                if mapped not in new_keys:
                    new_keys.append(mapped)
                if mapped not in canonical_used:
                    canonical_used.append(mapped)
            rebuilt_parts.append("{" + ", ".join(new_keys) + "}")
            if not is_multi:
                break

        if not matched_any_group:
            continue

        pieces.append(text[cursor : match.start()])
        # Drop invisible \nocite{...} from prose while recording its cited keys
        if not is_nocite:
            pieces.append("".join(rebuilt_parts))
        cursor = pos

    pieces.append(text[cursor:])
    return "".join(pieces), rewritten_count, canonical_used


def normalize_inline_math(text: str) -> str:
    """Convert `\\(...\\)`, `\\begin{math}...\\end{math}`, and `\\ensuremath{...}` to `$...$`.

    Protects escaped currency `\\$` so it is never treated as a math delimiter.
    """
    if not text:
        return ""

    # Protect escaped \$ (odd number of backslashes before $)
    out_chars: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "$" and is_escaped(text, i):
            # Replace trailing \$ with token (keep any preceding \\ pairs intact)
            out_chars.pop()  # remove the escaping backslash
            out_chars.append(ESC_DOLLAR_TOKEN)
            i += 1
        else:
            out_chars.append(text[i])
            i += 1
    s = "".join(out_chars)

    # Convert \( ... \) -> $...$
    s = re.sub(
        r"\\\(\s*(.*?)\s*\\\)",
        lambda m: f"${m.group(1).strip()}$" if m.group(1).strip() else "",
        s,
        flags=re.DOTALL,
    )

    # Convert \begin{math} ... \end{math} -> $...$
    s = re.sub(
        r"\\begin\s*\{\s*math\s*\}\s*(.*?)\s*\\end\s*\{\s*math\s*\}",
        lambda m: f"${m.group(1).strip()}$" if m.group(1).strip() else "",
        s,
        flags=re.DOTALL,
    )

    # Convert \ensuremath{...} when outside $...$
    em_re = re.compile(r"\\ensuremath(?![A-Za-z])")
    cursor = 0
    pieces: List[str] = []
    dollar_open = False
    for match in em_re.finditer(s):
        if match.start() < cursor or is_escaped(s, match.start()):
            continue
        segment = s[cursor : match.start()]
        dollar_open ^= (segment.count("$") % 2) == 1
        grp = read_balanced_group(s, match.end(), "{", "}")
        if grp is None:
            continue
        inner, end_pos = grp
        pieces.append(segment)
        if dollar_open:
            pieces.append(inner.strip())
        else:
            pieces.append(f"${inner.strip()}$")
        cursor = end_pos
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # Trim outer spaces inside single $ ... $ while preserving math content.
    # Inline math in TeX cannot cross paragraph breaks (\n\n), preventing a stray '$'
    # or array column spec >{$}c<{$} from swallowing multiple paragraphs.
    def _trim_dollar(m: re.Match[str]) -> str:
        body = " ".join(m.group(1).split())
        return f"${body}$" if body else ""

    s = re.sub(
        r"(?<!\$)\$(?!\$)[ \t]*((?:(?!\n\s*\n)[^$]){1,2000}?)[ \t]*(?<!\$)\$(?!\$)",
        _trim_dollar,
        s,
    )
    return s.replace(ESC_DOLLAR_TOKEN, r"\$")


def normalize_block_formula(raw_inner: str, env_name: str = "equation") -> str:
    """Normalize any block math environment into unified `\\begin{equation}...\\end{equation}`."""
    s = raw_inner.strip()
    # Strip labels and numbering toggles without touching mathematical macros
    s = _strip_cmd_with_one_arg(s, DROP_ONE_ARG_RE, only_names={"label"})
    s = re.sub(r"\\(?:nonumber|notag)\b", "", s)
    s = "\n".join(line.strip() for line in s.splitlines() if line.strip())

    has_inner_block = bool(
        re.search(r"\\begin\s*\{\s*(?:aligned|gathered|split|cases|array|[pbvBV]?matrix)\*?\s*\}", s)
    )
    if not has_inner_block and ("&" in s or r"\\" in s):
        if env_name in MULTILINE_ALIGN_ENVS:
            s = f"\\begin{{aligned}}\n{s}\n\\end{{aligned}}"
        elif env_name in MULTILINE_GATHER_ENVS:
            s = f"\\begin{{gathered}}\n{s}\n\\end{{gathered}}"

    return f"\\begin{{equation}}\n{s}\n\\end{{equation}}"


def _strip_cmd_with_one_arg(
    text: str,
    pattern: re.Pattern[str],
    only_names: set[str] | None = None,
) -> str:
    pieces: List[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() < cursor or is_escaped(text, match.start()):
            continue
        cmd_raw = match.group(0).lstrip("\\").rstrip("*")
        if only_names is not None and cmd_raw not in only_names:
            continue
        pos = match.end()
        opt = read_balanced_group(text, pos, "[", "]", allow_newline_before_open=False)
        if opt is not None:
            pos = opt[1]
        grp = read_balanced_group(text, pos, "{", "}")
        if grp is not None:
            pos = grp[1]
        pieces.append(text[cursor : match.start()])
        cursor = pos
    pieces.append(text[cursor:])
    return "".join(pieces)


def _strip_cmd_with_two_args(text: str, pattern: re.Pattern[str]) -> str:
    pieces: List[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() < cursor or is_escaped(text, match.start()):
            continue
        pos = match.end()
        grp1 = read_balanced_group(text, pos, "{", "}")
        if grp1 is None:
            continue
        grp2 = read_balanced_group(text, grp1[1], "{", "}")
        if grp2 is None:
            continue
        pieces.append(text[cursor : match.start()])
        cursor = grp2[1]
    pieces.append(text[cursor:])
    return "".join(pieces)


def unwrap_text_formatting(text: str) -> str:
    """Iteratively unwrap `\\textbf{...}`, `\\emph{...}`, etc. on non-math prose."""
    current = text
    for _ in range(6):
        changed = False
        pieces: List[str] = []
        cursor = 0
        for match in UNWRAP_TEXT_RE.finditer(current):
            if match.start() < cursor or is_escaped(current, match.start()):
                continue
            grp = read_balanced_group(current, match.end(), "{", "}")
            if grp is None:
                continue
            pieces.append(current[cursor : match.start()])
            pieces.append(grp[0])
            cursor = grp[1]
            changed = True
        if changed:
            pieces.append(current[cursor:])
            current = "".join(pieces)

        new_legacy = LEGACY_FONT_SWITCH_RE.sub(r"\1", current)
        if new_legacy != current:
            current = new_legacy
            changed = True
        if not changed:
            break
    return current


def clean_prose_latex(masked_text: str) -> str:
    """Clean layout/formatting noise from prose whose math & citations are already masked."""
    s = masked_text
    s = _strip_cmd_with_two_args(s, DROP_TWO_ARGS_RE)
    s = _strip_cmd_with_one_arg(s, DROP_ONE_ARG_RE)
    s = ZERO_ARG_RE.sub(" ", s)
    # Remove stray float/width bracket specifiers like [htpb], [!t], [H], [width=0.8\linewidth]
    s = re.sub(r"\[\s*!?(?:[htbpH]{1,4}|width\s*=[^\]]+|scale\s*=[^\]]+)\s*\]", "", s)
    s = unwrap_text_formatting(s)
    # Replace line-break \\ (with optional *[4pt]) and non-breaking ~ with space
    s = re.sub(r"\\\\\*?(?:\s*\[[^\]]*\])?", " ", s)
    s = s.replace("~", " ")
    # Normalize LaTeX quotes ``...'' -> "..."
    s = s.replace("``", '"').replace("''", '"')
    # Strip leftover empty braces {}
    s = re.sub(r"\{\s*\}", "", s)
    return s


def clean_heading_title(raw_title: str) -> str:
    """Clean a section/chapter/document heading title while preserving inline math."""
    s = normalize_inline_math(raw_title)
    # Mask inline math before unwrapping formatting commands
    math_bank: List[str] = []

    def _mask_math(m: re.Match[str]) -> str:
        idx = len(math_bank)
        math_bank.append(m.group(0))
        return f"__HMATH_{idx}__"

    # Mask inline math safely (bounded within single paragraph, protecting \$)
    chars: List[str] = []
    idx_c = 0
    while idx_c < len(s):
        if s[idx_c] == "$" and is_escaped(s, idx_c):
            chars.pop()
            chars.append(ESC_DOLLAR_TOKEN)
            idx_c += 1
        else:
            chars.append(s[idx_c])
            idx_c += 1
    s_prot = "".join(chars)
    s_prot = re.sub(
        r"(?<!\$)\$(?!\$)(?:(?!\n\s*\n)[^$]){1,1000}?(?<!\$)\$(?!\$)",
        _mask_math,
        s_prot,
    )
    s = s_prot.replace(ESC_DOLLAR_TOKEN, r"\$")
    s = clean_prose_latex(s)
    # Remove remaining unescaped braces around words
    s = s.replace("{", "").replace("}", "")
    for idx, m_val in enumerate(math_bank):
        s = s.replace(f"__HMATH_{idx}__", m_val)
    return " ".join(s.split()).strip()


def clean_figure_or_table_block(
    raw_block: str,
    version_str: str,
    ver_key_map: Dict[Tuple[str, str], str],
    fallback_key_map: Dict[str, str],
) -> Tuple[str, int, List[str]]:
    """Clean layout clutter (`[htpb]`, `\\centering`, `\\midrule`, `\\hline`) from Figure/Table blocks."""
    s = raw_block.strip()
    # Remove optional placement argument right after \begin{figure|table|...}[htpb]
    s = re.sub(
        r"^(\\begin\s*\{\s*[A-Za-z]+\*?\s*\})\s*\[[^\]]*\]",
        r"\1",
        s,
    )
    s = normalize_inline_math(s)
    s, rew_cnt, cited_used = rewrite_citations_in_text(s, version_str, ver_key_map, fallback_key_map)
    s = _strip_cmd_with_two_args(s, DROP_TWO_ARGS_RE)
    s = _strip_cmd_with_one_arg(s, DROP_ONE_ARG_RE)
    s = ZERO_ARG_RE.sub("", s)
    # Remove includegraphics optional sizing [width=...] while keeping \includegraphics{file}
    s = re.sub(r"(\\includegraphics\*?)\s*\[[^\]]*\]", r"\1", s)
    lines = [line.strip() for line in s.splitlines() if line.strip()]
    return "\n".join(lines), rew_cnt, cited_used
