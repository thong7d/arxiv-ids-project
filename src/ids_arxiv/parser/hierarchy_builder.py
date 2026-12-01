"""Dual-stack LaTeX document hierarchy builder (`heading_stack` + `env_stack`)."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from .deduplicator import DraftNode
from .normalizer import (
    ESC_DOLLAR_TOKEN,
    clean_figure_or_table_block,
    clean_heading_title,
    normalize_block_formula,
)
from .scanner import find_matching_env_end, is_escaped, read_balanced_group
from .sentence_splitter import split_segment_to_leaves

HEADING_SPECS: Dict[str, Tuple[int, str]] = {
    "part": (1, "chapter"),
    "chapter": (2, "chapter"),
    "section": (3, "section"),
    "subsection": (4, "subsection"),
    "subsubsection": (5, "subsubsection"),
    "paragraph": (6, "paragraph"),
    "subparagraph": (7, "paragraph"),
}

FIGURE_TABLE_ENVS = (
    "figure",
    "figure*",
    "subfigure",
    "wrapfigure",
    "sidewaysfigure",
    "table",
    "table*",
    "wraptable",
    "sidewaystable",
    "longtable",
    "algorithm",
    "algorithm*",
)

BLOCK_MATH_ENVS = (
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "multline*",
    "flalign",
    "flalign*",
    "alignat",
    "alignat*",
    "eqnarray",
    "eqnarray*",
    "displaymath",
)

LIST_ENVS = frozenset({"itemize", "enumerate", "description"})
ACK_ENVS = frozenset({"acks", "acknowledgments", "acknowledgements"})
THEOREM_ENVS = frozenset(
    {
        "theorem",
        "theorem*",
        "lemma",
        "lemma*",
        "proposition",
        "proposition*",
        "corollary",
        "corollary*",
        "definition",
        "definition*",
        "remark",
        "remark*",
        "example",
        "example*",
        "assumption",
        "assumption*",
        "proof",
    }
)

FRONTMATTER_DROP_CMDS = (
    "title",
    "subtitle",
    "runningtitle",
    "shorttitle",
    "author",
    "affil",
    "affiliation",
    "address",
    "institute",
    "email",
    "ead",
    "orcid",
    "thanks",
    "keywords",
    "pacs",
    "subjclass",
    "date",
)

FRONTMATTER_CMD_RE = re.compile(
    r"\\(?:" + "|".join(sorted(FRONTMATTER_DROP_CMDS, key=len, reverse=True)) + r")\*?(?![A-Za-z])"
)


def extract_latex_title(body: str, preamble: str = "") -> Optional[str]:
    """Extract document title from `\\title[short]{Full Title}` if present."""
    title_re = re.compile(r"\\title\*?(?![A-Za-z])")
    for source in (body, preamble):
        if not source:
            continue
        for match in title_re.finditer(source):
            if is_escaped(source, match.start()):
                continue
            pos = match.end()
            opt = read_balanced_group(source, pos, "[", "]", allow_newline_before_open=False)
            if opt is not None:
                pos = opt[1]
            grp = read_balanced_group(source, pos, "{", "}")
            if grp is not None:
                cleaned = clean_heading_title(grp[0])
                if cleaned:
                    return cleaned
    return None


def _strip_frontmatter(body: str) -> str:
    """Strip author/affiliation/title metadata declarations while keeping `abstract` intact."""
    s = body
    # Unwrap \begin{frontmatter} ... \end{frontmatter} (Elsevier elsarticle) so abstract inside stays
    s = re.sub(r"\\(?:begin|end)\s*\{\s*frontmatter\s*\}", "\n", s)
    # Drop keyword environments
    s = re.sub(
        r"\\begin\s*\{\s*(?:IEEEkeywords|keywords|CCSXML)\s*\}.*?\\end\s*\{\s*(?:IEEEkeywords|keywords|CCSXML)\s*\}",
        "\n",
        s,
        flags=re.DOTALL,
    )

    pieces: List[str] = []
    cursor = 0
    for match in FRONTMATTER_CMD_RE.finditer(s):
        if match.start() < cursor or is_escaped(s, match.start()):
            continue
        pos = match.end()
        opt = read_balanced_group(s, pos, "[", "]", allow_newline_before_open=False)
        if opt is not None:
            pos = opt[1]
        grp = read_balanced_group(s, pos, "{", "}")
        if grp is not None:
            pos = grp[1]
        pieces.append(s[cursor : match.start()])
        cursor = pos
    pieces.append(s[cursor:])
    s = "".join(pieces)
    s = re.sub(r"\\maketitle\b", "\n", s)
    return s


def _extract_atomic_leaf_blocks(
    body: str,
    version_str: str,
    ver_key_map: Dict[Tuple[str, str], str],
    fallback_key_map: Dict[str, str],
) -> Tuple[str, Dict[str, DraftNode], int]:
    """Extract `figure` (including tables) and `formula` blocks into `leaf_bank` and replace with tokens."""
    leaf_bank: Dict[str, DraftNode] = {}
    rewrites_total = 0

    def _put_leaf(node: DraftNode) -> str:
        key = str(len(leaf_bank))
        leaf_bank[key] = node
        return f"\n\x00LEAF_{key}_\x00\n"

    # 1. Extract Figure / Table / Algorithm environments first (tables may contain inline/display math)
    fig_env_re = re.compile(
        r"\\begin\s*\{\s*(" + "|".join(re.escape(e) for e in FIGURE_TABLE_ENVS) + r")\s*\}"
    )
    s = body
    cursor = 0
    pieces: List[str] = []
    while True:
        match = fig_env_re.search(s, cursor)
        if not match:
            break
        if is_escaped(s, match.start()):
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        env_name = match.group(1)
        end_span = find_matching_env_end(s, match.end(), env_name)
        if end_span is None:
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        raw_block = s[match.start() : end_span[1]]
        cleaned_fig, r_cnt, cited_used = clean_figure_or_table_block(
            raw_block, version_str, ver_key_map, fallback_key_map
        )
        rewrites_total += r_cnt
        pieces.append(s[cursor : match.start()])
        pieces.append(_put_leaf(DraftNode(kind="figure", content=cleaned_fig, cited_keys=cited_used)))
        cursor = end_span[1]
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # Also catch standalone top-level \begin{tabular}...\end{tabular} not wrapped in \begin{table}
    tab_re = re.compile(r"\\begin\s*\{\s*(tabular\*?|tabularx)\s*\}")
    cursor = 0
    pieces = []
    while True:
        match = tab_re.search(s, cursor)
        if not match:
            break
        if is_escaped(s, match.start()):
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        env_name = match.group(1)
        end_span = find_matching_env_end(s, match.end(), env_name)
        if end_span is None:
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        raw_block = s[match.start() : end_span[1]]
        cleaned_tab, r_cnt, cited_used = clean_figure_or_table_block(
            raw_block, version_str, ver_key_map, fallback_key_map
        )
        rewrites_total += r_cnt
        pieces.append(s[cursor : match.start()])
        pieces.append(_put_leaf(DraftNode(kind="figure", content=cleaned_tab, cited_keys=cited_used)))
        cursor = end_span[1]
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # 2. Extract named Block Math environments (\begin{equation|align|gather|...} ... \end{...})
    math_env_re = re.compile(
        r"\\begin\s*\{\s*(" + "|".join(re.escape(e) for e in BLOCK_MATH_ENVS) + r")\s*\}"
    )
    cursor = 0
    pieces = []
    while True:
        match = math_env_re.search(s, cursor)
        if not match:
            break
        if is_escaped(s, match.start()):
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        env_name = match.group(1)
        end_span = find_matching_env_end(s, match.end(), env_name)
        if end_span is None:
            pieces.append(s[cursor : match.end()])
            cursor = match.end()
            continue
        inner_math = s[match.end() : end_span[0]]
        norm_eq = normalize_block_formula(inner_math, env_name=env_name)
        pieces.append(s[cursor : match.start()])
        pieces.append(_put_leaf(DraftNode(kind="formula", content=norm_eq)))
        cursor = end_span[1]
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # 3. Extract \[ ... \] display math, strictly distinguishing \\[2pt] (line break) via is_escaped!
    # Note: in `\[`, index of `[` has 1 preceding `\` -> is_escaped(s, idx_of_bracket) is True,
    # whereas in `\\[2pt]`, index of `[` has 2 preceding `\` -> is_escaped(s, idx_of_bracket) is False!
    # Specifically, `\[` starts at backslash `bs_idx` where `not is_escaped(s, bs_idx)` and `s[bs_idx+1] == '['`.
    pieces = []
    cursor = 0
    n = len(s)
    i = 0
    while i < n - 1:
        if s[i] == "\\" and s[i + 1] == "[" and not is_escaped(s, i):
            # Find matching unescaped \]
            j = i + 2
            close_pos: Optional[int] = None
            while j < n - 1:
                if s[j] == "\\" and s[j + 1] == "]" and not is_escaped(s, j):
                    close_pos = j
                    break
                j += 1
            if close_pos is not None:
                inner_math = s[i + 2 : close_pos]
                norm_eq = normalize_block_formula(inner_math, env_name="displaymath")
                pieces.append(s[cursor:i])
                pieces.append(_put_leaf(DraftNode(kind="formula", content=norm_eq)))
                cursor = close_pos + 2
                i = cursor
                continue
        i += 1
    pieces.append(s[cursor:])
    s = "".join(pieces)

    # 4. Extract $$ ... $$ display math (protecting escaped \$ first)
    chars: List[str] = []
    k = 0
    while k < len(s):
        if s[k] == "$" and is_escaped(s, k):
            chars.pop()
            chars.append(ESC_DOLLAR_TOKEN)
            k += 1
        else:
            chars.append(s[k])
            k += 1
    s_prot = "".join(chars)

    def _replace_double_dollar(m: re.Match[str]) -> str:
        inner = m.group(1).replace(ESC_DOLLAR_TOKEN, r"\$")
        norm_eq = normalize_block_formula(inner, env_name="displaymath")
        return _put_leaf(DraftNode(kind="formula", content=norm_eq))

    s_prot = re.sub(r"\$\$(.+?)\$\$", _replace_double_dollar, s_prot, flags=re.DOTALL)
    s = s_prot.replace(ESC_DOLLAR_TOKEN, r"\$")

    return s, leaf_bank, rewrites_total


def _prune_empty_containers(node: DraftNode) -> None:
    """Recursively prune degenerate `list`/`item`/`paragraph` containers that ended up with 0 children."""
    kept_children: List[DraftNode] = []
    for ch in node.children:
        _prune_empty_containers(ch)
        if ch.kind in {"list", "item"} and not ch.children:
            continue
        kept_children.append(ch)
    node.children = kept_children


def build_version_hierarchy(
    stripped_body: str,
    preamble: str,
    fallback_title: str,
    version_str: str,
    ver_key_map: Dict[Tuple[str, str], str],
    fallback_key_map: Dict[str, str],
) -> Tuple[DraftNode, int, float]:
    """Parse one version's cleaned compilation unit into a `DraftNode` tree using Dual-Stack AST.

    Returns `(root_node, rewritten_cite_count, unhandled_macro_ratio)`.
    """
    doc_title = extract_latex_title(stripped_body, preamble) or clean_heading_title(fallback_title) or "Document"
    root = DraftNode(kind="document", content=doc_title)

    clean_body = _strip_frontmatter(stripped_body)
    tokenized_body, leaf_bank, block_rewrites = _extract_atomic_leaf_blocks(
        clean_body, version_str, ver_key_map, fallback_key_map
    )

    heading_stack: List[Tuple[int, DraftNode]] = [(0, root)]
    env_stack: List[Tuple[str, DraftNode]] = []
    rewrites_total = block_rewrites

    def _current_parent() -> DraftNode:
        return env_stack[-1][1] if env_stack else heading_stack[-1][1]

    def _flush_buffer(buf_chunks: List[str]) -> None:
        nonlocal rewrites_total
        if not buf_chunks:
            return
        raw_seg = "".join(buf_chunks)
        buf_chunks.clear()
        if not raw_seg.strip():
            return
        parent = _current_parent()
        items, r_cnt = split_segment_to_leaves(raw_seg, version_str, ver_key_map, fallback_key_map)
        rewrites_total += r_cnt
        for item_type, payload, cited_used in items:
            if item_type == "leaf_ref":
                leaf_node = leaf_bank.get(payload)
                if leaf_node is not None:
                    parent.children.append(leaf_node)
            else:
                parent.children.append(
                    DraftNode(kind="sentence", content=payload, cited_keys=cited_used)
                )

    # Structural token scanner: headings, \appendix, \abstract{...}, \begin{...}, \end{...}, \item
    struct_re = re.compile(
        r"\\(?P<heading>part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?(?![A-Za-z])"
        r"|\\(?P<appendix>appendix)(?![A-Za-z])"
        r"|\\(?P<abs_cmd>abstract)(?![A-Za-z])"
        r"|\\(?P<begin_end>begin|end)\s*\{\s*(?P<env>[A-Za-z]+\*?)\s*\}"
        r"|\\(?P<item>item)(?![A-Za-z])"
    )

    buffer: List[str] = []
    cursor = 0
    n = len(tokenized_body)

    for match in struct_re.finditer(tokenized_body):
        if match.start() < cursor or is_escaped(tokenized_body, match.start()):
            continue

        if match.group("heading"):
            h_cmd = match.group("heading")
            pos = match.end()
            opt = read_balanced_group(tokenized_body, pos, "[", "]", allow_newline_before_open=False)
            if opt is not None:
                pos = opt[1]
            title_grp = read_balanced_group(tokenized_body, pos, "{", "}")
            if title_grp is None:
                continue

            buffer.append(tokenized_body[cursor : match.start()])
            _flush_buffer(buffer)
            cursor = title_grp[1]

            # Close any dangling environments opened inside the previous section
            env_stack.clear()

            weight, semantic_kind = HEADING_SPECS[h_cmd]
            while len(heading_stack) > 1 and heading_stack[-1][0] >= weight:
                heading_stack.pop()

            h_title = clean_heading_title(title_grp[0]) or h_cmd.capitalize()
            h_node = DraftNode(kind=semantic_kind, content=h_title)
            heading_stack[-1][1].children.append(h_node)
            heading_stack.append((weight, h_node))
            continue

        if match.group("appendix"):
            buffer.append(tokenized_body[cursor : match.start()])
            _flush_buffer(buffer)
            cursor = match.end()
            env_stack.clear()
            while len(heading_stack) > 1:
                heading_stack.pop()
            continue

        if match.group("abs_cmd"):
            # Macro form \abstract{...}
            grp = read_balanced_group(tokenized_body, match.end(), "{", "}")
            if grp is None:
                continue
            buffer.append(tokenized_body[cursor : match.start()])
            _flush_buffer(buffer)
            cursor = grp[1]

            abs_node = DraftNode(kind="section", content="Abstract")
            root.children.append(abs_node)
            env_stack.append(("abstract", abs_node))
            buffer.append(grp[0])
            _flush_buffer(buffer)
            env_stack.pop()
            continue

        if match.group("begin_end"):
            action = match.group("begin_end")
            env_name = match.group("env")
            env_lower = env_name.lower()

            if action == "begin":
                if env_lower == "appendices":
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    cursor = match.end()
                    env_stack.clear()
                    while len(heading_stack) > 1:
                        heading_stack.pop()
                    continue

                if env_lower == "abstract" or env_lower in ACK_ENVS:
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    cursor = match.end()
                    sec_label = "Abstract" if env_lower == "abstract" else "Acknowledgements"
                    sec_node = DraftNode(kind="section", content=sec_label)
                    heading_stack[0][1].children.append(sec_node)
                    env_stack.append((env_lower, sec_node))
                    continue

                if env_lower in LIST_ENVS:
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    pos = match.end()
                    # Skip optional list config e.g. \begin{enumerate}[label=(\roman*)]
                    opt = read_balanced_group(
                        tokenized_body, pos, "[", "]", allow_newline_before_open=False
                    )
                    if opt is not None:
                        pos = opt[1]
                    cursor = pos
                    parent = _current_parent()
                    list_node = DraftNode(kind="list", content=env_lower)
                    parent.children.append(list_node)
                    env_stack.append((env_lower, list_node))
                    continue

                if env_lower in THEOREM_ENVS:
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    pos = match.end()
                    opt = read_balanced_group(
                        tokenized_body, pos, "[", "]", allow_newline_before_open=False
                    )
                    opt_title = ""
                    if opt is not None:
                        opt_title = clean_heading_title(opt[0])
                        pos = opt[1]
                    cursor = pos
                    base_label = env_lower.rstrip("*").capitalize()
                    full_label = f"{base_label} ({opt_title})" if opt_title else base_label
                    parent = _current_parent()
                    thm_node = DraftNode(kind="paragraph", content=full_label)
                    parent.children.append(thm_node)
                    env_stack.append((env_lower, thm_node))
                    continue

            else:
                # action == "end"
                if env_lower in LIST_ENVS:
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    cursor = match.end()
                    if env_stack and env_stack[-1][0] == "item":
                        env_stack.pop()
                    if env_stack and env_stack[-1][0] == env_lower:
                        env_stack.pop()
                    continue

                if env_lower == "abstract" or env_lower in ACK_ENVS or env_lower in THEOREM_ENVS:
                    buffer.append(tokenized_body[cursor : match.start()])
                    _flush_buffer(buffer)
                    cursor = match.end()
                    # Pop back to matching env if present on env_stack
                    for idx in range(len(env_stack) - 1, -1, -1):
                        if env_stack[idx][0] == env_lower:
                            del env_stack[idx:]
                            break
                    continue

            continue

        if match.group("item"):
            # Only treat \item as structural when inside a list environment
            has_enclosing_list = any(e[0] in LIST_ENVS for e in env_stack)
            if not has_enclosing_list:
                continue

            buffer.append(tokenized_body[cursor : match.start()])
            _flush_buffer(buffer)

            pos = match.end()
            opt = read_balanced_group(tokenized_body, pos, "[", "]", allow_newline_before_open=False)
            item_label = "item"
            if opt is not None:
                cleaned_lbl = clean_heading_title(opt[0])
                if cleaned_lbl:
                    item_label = cleaned_lbl
                pos = opt[1]
            cursor = pos

            if env_stack and env_stack[-1][0] == "item":
                env_stack.pop()

            list_parent = _current_parent()
            item_node = DraftNode(kind="item", content=item_label)
            list_parent.children.append(item_node)
            env_stack.append(("item", item_node))

    if cursor < n:
        buffer.append(tokenized_body[cursor:])
    _flush_buffer(buffer)

    _prune_empty_containers(root)

    # Compute cleanliness metric: fraction of sentences containing leftover non-allowed \commands
    sentences: List[str] = []

    def _collect_sents(curr: DraftNode) -> None:
        if curr.kind == "sentence":
            sentences.append(curr.content)
        for ch in curr.children:
            _collect_sents(ch)

    _collect_sents(root)
    unhandled_sents = 0
    allowed_inline_re = re.compile(
        r"\\(?:cite[A-Za-z]*\*?|nocite|eqref|autoref|cref|Cref|ref|pageref|url|href|\$|%|&|_|#|{|\})\b|\\[\$%&_#{}]"
    )
    for sent in sentences:
        # Mask inline math $...$ before checking leftover commands
        no_math = re.sub(r"(?<!\\)\$[^$]+(?<!\\)\$", "", sent)
        stripped_allowed = allowed_inline_re.sub("", no_math)
        if re.search(r"\\[A-Za-z]{2,}", stripped_allowed):
            unhandled_sents += 1

    unhandled_ratio = (unhandled_sents / len(sentences)) if sentences else 0.0
    return root, rewrites_total, round(unhandled_ratio, 6)
