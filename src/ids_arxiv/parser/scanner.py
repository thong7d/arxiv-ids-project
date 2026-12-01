"""Linear-time, brace-balanced LaTeX scanner, safe comment stripper, and bounded macro expander."""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

VERBATIM_ENVS = ("verbatim", "verbatim*", "lstlisting", "minted", "comment")

PROTECTED_MACRO_NAMES = frozenset(
    {
        "documentclass",
        "usepackage",
        "begin",
        "end",
        "part",
        "chapter",
        "section",
        "subsection",
        "subsubsection",
        "paragraph",
        "subparagraph",
        "item",
        "label",
        "ref",
        "eqref",
        "autoref",
        "cref",
        "Cref",
        "cite",
        "citet",
        "citep",
        "citealt",
        "citealp",
        "citeauthor",
        "citeyear",
        "citenum",
        "parencite",
        "textcite",
        "autocite",
        "footcite",
        "supercite",
        "nocite",
        "cites",
        "bibliography",
        "bibliographystyle",
        "addbibresource",
        "printbibliography",
        "bibitem",
        "newblock",
        "input",
        "include",
        "subfile",
        "import",
        "subimport",
        "title",
        "author",
        "maketitle",
        "caption",
        "footnote",
        "url",
        "href",
        "textbf",
        "textit",
        "emph",
        "underline",
        "textrm",
        "textsf",
        "texttt",
        "textsc",
        "appendix",
        "centering",
        "hline",
        "toprule",
        "midrule",
        "bottomrule",
    }
)


def is_escaped(text: str, index: int) -> bool:
    """Return True iff character at `index` is preceded by an odd number of backslashes."""
    backslashes = 0
    pos = index - 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return (backslashes % 2) == 1


def read_balanced_group(
    text: str,
    pos: int,
    open_ch: str = "{",
    close_ch: str = "}",
    allow_leading_ws: bool = True,
    allow_newline_before_open: bool = True,
) -> Optional[Tuple[str, int]]:
    """Read a balanced `{...}` or `[...]` group starting at `pos`.

    Returns `(inner_content, end_pos_exclusive)` or `None` if no matching group starts at `pos`.
    """
    n = len(text)
    i = pos
    if allow_leading_ws:
        newlines = 0
        while i < n and text[i] in " \t\r\n":
            if text[i] == "\n":
                newlines += 1
                if not allow_newline_before_open or newlines > 1:
                    return None
            i += 1
    if i >= n or text[i] != open_ch or is_escaped(text, i):
        return None

    depth = 1
    start_inner = i + 1
    i += 1
    while i < n and depth > 0:
        ch = text[i]
        if (ch == open_ch or ch == close_ch) and not is_escaped(text, i):
            if ch == open_ch:
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    return text[start_inner:i], i + 1
        i += 1
    return None


def strip_comments(text: str) -> str:
    """Remove LaTeX `%` comments while preserving `\\%`, verbatim blocks, `\\verb`, and `\\url`/`\\href`."""
    if not text:
        return ""

    # 1. Temporarily shield verbatim environments, \verb|...|, and \url{...} / \href{...}
    shields: list[str] = []

    def _put_shield(raw: str) -> str:
        idx = len(shields)
        shields.append(raw)
        return f"\x00SHIELD_{idx}_\x00"

    env_pattern = re.compile(
        r"\\begin\{(" + "|".join(re.escape(e) for e in VERBATIM_ENVS) + r")\}"
        r"(.*?)\\end\{\1\}",
        re.DOTALL,
    )

    def _replace_verbatim_env(match: re.Match[str]) -> str:
        env_name = match.group(1)
        if env_name == "comment":
            return "\n"
        return _put_shield(match.group(0))

    working = env_pattern.sub(_replace_verbatim_env, text)

    # Shield inline \verb*<char>...<char>
    verb_pattern = re.compile(r"\\verb\*?([^a-zA-Z0-9\s\*])(.*?)\1")
    working = verb_pattern.sub(lambda m: _put_shield(m.group(0)), working)

    # Shield \url{...} and \href{...}{...} using balanced brace reader so %20 inside URLs stays intact
    url_cmd_re = re.compile(r"\\(?:url|href)\b")
    out_chunks: list[str] = []
    cursor = 0
    for match in url_cmd_re.finditer(working):
        if match.start() < cursor or is_escaped(working, match.start()):
            continue
        cmd = match.group(0)
        grp1 = read_balanced_group(working, match.end(), "{", "}")
        if grp1 is None:
            continue
        end_pos = grp1[1]
        if cmd == r"\href":
            grp2 = read_balanced_group(working, end_pos, "{", "}")
            if grp2 is not None:
                end_pos = grp2[1]
        out_chunks.append(working[cursor : match.start()])
        out_chunks.append(_put_shield(working[match.start() : end_pos]))
        cursor = end_pos
    out_chunks.append(working[cursor:])
    working = "".join(out_chunks)

    # 2. Strip comments line by line
    cleaned_lines: list[str] = []
    for line in working.split("\n"):
        cut_idx: Optional[int] = None
        for idx, ch in enumerate(line):
            if ch == "%" and not is_escaped(line, idx):
                cut_idx = idx
                break
        if cut_idx is None:
            cleaned_lines.append(line)
        else:
            prefix = line[:cut_idx]
            if prefix.strip() == "":
                # Pure comment line -> drop without adding extra blank lines
                continue
            cleaned_lines.append(prefix)
    result = "\n".join(cleaned_lines)

    # 3. Restore shielded blocks
    for idx, raw in enumerate(shields):
        result = result.replace(f"\x00SHIELD_{idx}_\x00", raw)
    return result


def find_matching_env_end(text: str, body_start: int, env_name: str) -> Optional[Tuple[int, int]]:
    """Find matching `\\end{env_name}` from `body_start`, tracking nested `\\begin{env_name}`."""
    esc = re.escape(env_name)
    token_re = re.compile(rf"\\(begin|end)\{{\s*{esc}\s*\}}")
    depth = 1
    for match in token_re.finditer(text, body_start):
        if is_escaped(text, match.start()):
            continue
        if match.group(1) == "begin":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return match.start(), match.end()
    return None


def extract_document_parts(full_tex: str) -> Tuple[str, str, bool]:
    """Split expanded LaTeX into `(preamble, body, has_document_env)`."""
    begin_match = re.search(r"\\begin\s*\{\s*document\s*\}", full_tex)
    if not begin_match:
        # Plain TeX fallback: strip trailing \bye if present
        body = re.sub(r"\\bye\b.*$", "", full_tex, flags=re.DOTALL)
        return "", body, False

    preamble = full_tex[: begin_match.start()]
    rest = full_tex[begin_match.end() :]
    end_match = re.search(r"\\end\s*\{\s*document\s*\}", rest)
    body = rest[: end_match.start()] if end_match else rest
    return preamble, body, True


def extract_preamble_macros(preamble: str, max_body_len: int = 300) -> Dict[str, Tuple[int, str]]:
    """Extract safe user-defined macros (`0..3` args) from preamble for structural/math expansion."""
    macros: Dict[str, Tuple[int, str]] = {}
    if not preamble:
        return macros

    # 1. \newcommand / \renewcommand / \providecommand
    nc_re = re.compile(r"\\(?:new|renew|provide)command\*?")
    for match in nc_re.finditer(preamble):
        if is_escaped(preamble, match.start()):
            continue
        pos = match.end()
        while pos < len(preamble) and preamble[pos] in " \t":
            pos += 1
        name: Optional[str] = None
        if pos < len(preamble) and preamble[pos] == "{":
            name_grp = read_balanced_group(preamble, pos, "{", "}", allow_leading_ws=False)
            if name_grp is None:
                continue
            raw_name, pos = name_grp
            raw_name = raw_name.strip()
            if raw_name.startswith("\\") and raw_name[1:].isalpha():
                name = raw_name[1:]
        elif pos < len(preamble) and preamble[pos] == "\\":
            m_name = re.match(r"\\([A-Za-z@]+)", preamble[pos:])
            if m_name:
                name = m_name.group(1)
                pos += m_name.end()
        if not name or name in PROTECTED_MACRO_NAMES or "@" in name:
            continue

        n_args = 0
        opt_args = read_balanced_group(preamble, pos, "[", "]", allow_newline_before_open=False)
        if opt_args is not None:
            arg_str, pos = opt_args
            if not arg_str.strip().isdigit():
                continue
            n_args = int(arg_str.strip())
            if n_args > 3:
                continue
            # Skip optional default argument e.g. \newcommand{\foo}[1][default]{...}
            opt_default = read_balanced_group(
                preamble, pos, "[", "]", allow_newline_before_open=False
            )
            if opt_default is not None:
                # Macros with optional arguments can be ambiguous; skip for safety
                continue

        body_grp = read_balanced_group(preamble, pos, "{", "}")
        if body_grp is None:
            continue
        body_text = body_grp[0]
        if len(body_text) > max_body_len:
            continue
        if re.search(rf"\\{re.escape(name)}(?![A-Za-z])", body_text):
            continue
        macros[name] = (n_args, body_text)

    # 2. TeX primitive \def\name#1#2{body}
    def_re = re.compile(r"\\def\s*\\([A-Za-z]+)((?:\s*#[1-3])*)")
    for match in def_re.finditer(preamble):
        if is_escaped(preamble, match.start()):
            continue
        name = match.group(1)
        if name in PROTECTED_MACRO_NAMES:
            continue
        params_raw = match.group(2) or ""
        param_nums = [int(x) for x in re.findall(r"#(\d)", params_raw)]
        if param_nums and param_nums != list(range(1, len(param_nums) + 1)):
            continue
        n_args = len(param_nums)
        body_grp = read_balanced_group(preamble, match.end(), "{", "}")
        if body_grp is None:
            continue
        body_text = body_grp[0]
        if len(body_text) > max_body_len:
            continue
        if re.search(rf"\\{re.escape(name)}(?![A-Za-z])", body_text):
            continue
        macros[name] = (n_args, body_text)

    return macros


def expand_simple_macros(
    text: str,
    macros: Dict[str, Tuple[int, str]],
    max_passes: int = 4,
) -> str:
    """Expand extracted preamble macros safely without matching command prefixes (`\\be` != `\\begin`)."""
    if not text or not macros:
        return text

    # Sort longest-first for regex alternation safety, though boundary (?![A-Za-z]) already isolates names
    names_alt = "|".join(re.escape(k) for k in sorted(macros, key=len, reverse=True))
    cmd_re = re.compile(rf"\\({names_alt})(?![A-Za-z])")

    current = text
    for _ in range(max_passes):
        changed = False
        pieces: list[str] = []
        cursor = 0
        for match in cmd_re.finditer(current):
            if match.start() < cursor or is_escaped(current, match.start()):
                continue
            name = match.group(1)
            n_args, template = macros[name]
            pos = match.end()
            args: list[str] = []
            ok = True
            if n_args == 0:
                # In TeX, a control word eats immediately following spaces/tabs unless followed by {}
                empty_brace = read_balanced_group(
                    current, pos, "{", "}", allow_leading_ws=False
                )
                if empty_brace is not None and empty_brace[0] == "":
                    pos = empty_brace[1]
            else:
                for _arg_idx in range(n_args):
                    grp = read_balanced_group(current, pos, "{", "}")
                    if grp is not None:
                        args.append(grp[0])
                        pos = grp[1]
                    else:
                        # Single-token unbraced argument fallback (e.g., \myvec x)
                        j = pos
                        while j < len(current) and current[j] in " \t":
                            j += 1
                        if j >= len(current) or current[j] in "\n{}[]":
                            ok = False
                            break
                        if current[j] == "\\":
                            m_tok = re.match(r"\\[A-Za-z]+|\\.", current[j:])
                            if not m_tok:
                                ok = False
                                break
                            args.append(m_tok.group(0))
                            pos = j + m_tok.end()
                        else:
                            args.append(current[j])
                            pos = j + 1
            if not ok:
                continue
            expanded = template
            for idx, val in enumerate(args, start=1):
                expanded = expanded.replace(f"#{idx}", val)
            pieces.append(current[cursor : match.start()])
            pieces.append(expanded)
            cursor = pos
            changed = True

        if not changed:
            break
        pieces.append(current[cursor:])
        current = "".join(pieces)

    return current
