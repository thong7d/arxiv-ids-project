"""Main compilation path detection and safe recursive multi-file TeX resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .scanner import (
    expand_simple_macros,
    extract_document_parts,
    extract_preamble_macros,
    is_escaped,
    read_balanced_group,
    strip_comments,
)

MAX_INCLUDE_DEPTH = 32
MAX_EXPANDED_CHARS = 15_000_000

NON_ROOT_CLASSES = frozenset({"subfiles", "standalone", "minimal", "preview"})
PREFERRED_MAIN_STEMS = frozenset({"main", "paper", "ms", "article", "manuscript", "root"})
AUX_STEM_KEYWORDS = ("supp", "supplement", "rebuttal", "response", "cover", "checklist", "erratum")


@dataclass
class ResolvedVersionSource:
    """Expanded compilation unit and provenance diagnostics for one paper version."""

    version_dir: Path
    has_tex: bool
    selected_root_file: Optional[str] = None
    included_files: List[str] = field(default_factory=list)
    ignored_orphan_files: List[str] = field(default_factory=list)
    missing_includes: List[str] = field(default_factory=list)
    encodings_used: Dict[str, str] = field(default_factory=dict)
    include_cycle_detected: bool = False
    path_traversal_blocked: bool = False
    plain_tex_fallback: bool = False
    preamble: str = ""
    body: str = ""
    expanded_macros_count: int = 0


def read_tex_safe(path: Path) -> Tuple[str, str]:
    """Read a TeX/BibTeX text file with deterministic encoding fallback (`utf-8-sig -> cp1252 -> latin-1`)."""
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            decoded = raw_bytes.decode(enc)
            normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
            return normalized, enc
        except UnicodeDecodeError:
            continue
    decoded = raw_bytes.decode("latin-1", errors="replace")
    return decoded.replace("\r\n", "\n").replace("\r", "\n"), "latin-1"


def extract_include_directives(
    clean_tex: str,
) -> List[Tuple[int, int, str, str, Optional[str]]]:
    """Locate include directives (`\\input`, `\\include`, `\\subfile`, `\\import`, `\\subimport`).

    Supports both braced `\\input{sec/intro}` and classic TeX unbraced `\\input sec/intro`.
    Returns `(start, end, cmd_name, arg1, arg2)`.
    """
    directives: List[Tuple[int, int, str, str, Optional[str]]] = []
    cmd_re = re.compile(
        r"\\(input|include|subfile|import|subimport|includefrom|inputfrom)(?![A-Za-z])"
    )
    cursor = 0
    n = len(clean_tex)
    for match in cmd_re.finditer(clean_tex):
        if match.start() < cursor or is_escaped(clean_tex, match.start()):
            continue
        # Skip if preceded on the same line by \newcommand / \def / \renewcommand / \let
        line_start = clean_tex.rfind("\n", 0, match.start()) + 1
        line_prefix = clean_tex[line_start : match.start()]
        if re.search(r"\\(?:new|renew|provide)command\b|\\def\b|\\let\b", line_prefix):
            continue

        cmd = match.group(1)
        pos = match.end()

        if cmd in {"import", "subimport", "includefrom", "inputfrom"}:
            grp1 = read_balanced_group(clean_tex, pos, "{", "}")
            if grp1 is None:
                continue
            grp2 = read_balanced_group(clean_tex, grp1[1], "{", "}")
            if grp2 is None:
                continue
            directives.append((match.start(), grp2[1], cmd, grp1[0].strip(), grp2[0].strip()))
            cursor = grp2[1]
            continue

        # Optional star e.g. \subfile*{...} or \input*{...}
        if pos < n and clean_tex[pos] == "*":
            pos += 1

        grp = read_balanced_group(clean_tex, pos, "{", "}")
        if grp is not None:
            target = grp[0].strip()
            if target:
                directives.append((match.start(), grp[1], cmd, target, None))
                cursor = grp[1]
            continue

        # Unbraced classic TeX syntax: \input filename
        if cmd == "input":
            j = pos
            while j < n and clean_tex[j] in " \t":
                j += 1
            if j > pos and j < n and clean_tex[j] not in "\n{}[]\\":
                m_tok = re.match(r"([^\s%{}]+)", clean_tex[j:])
                if m_tok:
                    target = m_tok.group(1).strip().strip('"').strip("'")
                    end_pos = j + m_tok.end()
                    if target:
                        directives.append((match.start(), end_pos, cmd, target, None))
                        cursor = end_pos

    return directives


def resolve_include_target(
    version_dir: Path,
    current_dir: Path,
    cmd: str,
    arg1: str,
    arg2: Optional[str] = None,
) -> Tuple[Optional[Path], bool]:
    """Resolve an include directive within `version_dir`.

    Returns `(resolved_path_or_none, blocked_traversal)`.
    """
    vroot = version_dir.resolve()
    clean1 = arg1.strip().strip('"').strip("'")
    if not clean1:
        return None, False

    candidate_bases: List[Path] = []
    if cmd in {"import", "includefrom"} and arg2 is not None:
        clean2 = arg2.strip().strip('"').strip("'")
        candidate_bases.append(version_dir / clean1 / clean2)
        candidate_bases.append(current_dir / clean1 / clean2)
    elif cmd in {"subimport", "inputfrom"} and arg2 is not None:
        clean2 = arg2.strip().strip('"').strip("'")
        candidate_bases.append(current_dir / clean1 / clean2)
        candidate_bases.append(version_dir / clean1 / clean2)
    else:
        # pdflatex resolves relative to the root working directory first, then current dir
        candidate_bases.append(version_dir / clean1)
        if current_dir != version_dir:
            candidate_bases.append(current_dir / clean1)

    saw_traversal = False
    for base in candidate_bases:
        variants = [base]
        if base.suffix.lower() != ".tex":
            variants.append(base.with_name(base.name + ".tex"))
        for cand in variants:
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if not resolved.is_relative_to(vroot):
                saw_traversal = True
                continue
            if resolved.is_file() and resolved.suffix.lower() == ".tex":
                return resolved, False

    return None, saw_traversal


def _detect_documentclass(clean_tex: str) -> Optional[str]:
    """Return document class name if `\\documentclass` is present, else `None`."""
    m = re.search(r"\\documentclass\s*(?:\[[^\]]*\]\s*)?\{\s*([^}\s]+)\s*\}", clean_tex)
    if m and not is_escaped(clean_tex, m.start()):
        return m.group(1).strip().lower()
    # Classic LaTeX 2.09 \documentstyle
    m_old = re.search(r"\\documentstyle\s*(?:\[[^\]]*\]\s*)?\{\s*([^}\s]+)\s*\}", clean_tex)
    if m_old and not is_escaped(clean_tex, m_old.start()):
        return m_old.group(1).strip().lower()
    return None


def resolve_compilation_unit(version_dir: Path, paper_dir_id: str = "") -> ResolvedVersionSource:
    """Identify the main `.tex` file in `version_dir` and recursively expand its compilation path."""
    version_dir = Path(version_dir)
    if not version_dir.is_dir():
        return ResolvedVersionSource(version_dir=version_dir, has_tex=False)

    vroot = version_dir.resolve()
    tex_files = sorted(
        (p.resolve() for p in version_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".tex"),
        key=lambda p: p.relative_to(vroot).as_posix(),
    )
    if not tex_files:
        return ResolvedVersionSource(version_dir=version_dir, has_tex=False)

    # 1. Read & strip comments on all .tex files once
    cleaned_map: Dict[Path, str] = {}
    encodings: Dict[str, str] = {}
    doc_classes: Dict[Path, Optional[str]] = {}
    has_begin_doc: Dict[Path, bool] = {}

    for tf in tex_files:
        raw_text, enc = read_tex_safe(tf)
        rel = tf.relative_to(vroot).as_posix()
        encodings[rel] = enc
        clean = strip_comments(raw_text)
        cleaned_map[tf] = clean
        doc_classes[tf] = _detect_documentclass(clean)
        has_begin_doc[tf] = bool(re.search(r"\\begin\s*\{\s*document\s*\}", clean))

    # 2. Build direct include edges among .tex files
    children_map: Dict[Path, List[Path]] = {tf: [] for tf in tex_files}

    for tf in tex_files:
        for _, _, cmd, arg1, arg2 in extract_include_directives(cleaned_map[tf]):
            target, _ = resolve_include_target(vroot, tf.parent, cmd, arg1, arg2)
            if target is not None and target in cleaned_map and target != tf:
                children_map[tf].append(target)

    def _reachable_set(start: Path) -> Set[Path]:
        visited: Set[Path] = set()
        stack = list(children_map.get(start, []))
        while stack:
            nxt = stack.pop()
            if nxt not in visited and nxt != start:
                visited.add(nxt)
                stack.extend(children_map.get(nxt, []))
        return visited

    reachable_map: Dict[Path, Set[Path]] = {tf: _reachable_set(tf) for tf in tex_files}
    in_degree: Dict[Path, int] = {tf: 0 for tf in tex_files}
    for u in tex_files:
        if doc_classes[u] in NON_ROOT_CLASSES:
            continue
        u_is_root_doc = doc_classes[u] is not None and has_begin_doc[u]
        for v in children_map[u]:
            v_reaches_u = u in reachable_map[v]
            v_is_root_doc = (
                doc_classes[v] is not None
                and doc_classes[v] not in NON_ROOT_CLASSES
                and has_begin_doc[v]
            )
            # Do not let a child->root include cycle demote the real \documentclass root
            if v_reaches_u and v_is_root_doc and not u_is_root_doc:
                continue
            in_degree[v] += 1

    # 3. Score candidates deterministically
    norm_paper_id = paper_dir_id.replace("-", "").replace(".", "").lower()

    def _score_candidate(tf: Path) -> Tuple[float, str]:
        clean = cleaned_map[tf]
        cls = doc_classes[tf]
        score = 0.0
        if cls is not None:
            if cls in NON_ROOT_CLASSES:
                score -= 80.0
            else:
                score += 60.0
        if has_begin_doc[tf]:
            score += 60.0
        if in_degree[tf] == 0:
            score += 40.0
        else:
            score -= 120.0 * in_degree[tf]

        score += 8.0 * len(reachable_map[tf])

        if re.search(r"\\(?:title|maketitle)\b|\\begin\s*\{\s*abstract\s*\}", clean):
            score += 15.0

        stem = tf.stem.lower()
        clean_stem = stem.replace("-", "").replace(".", "").replace("_", "")
        if any(kw in stem for kw in AUX_STEM_KEYWORDS):
            score -= 30.0
        elif stem in PREFERRED_MAIN_STEMS or (norm_paper_id and norm_paper_id in clean_stem):
            score += 15.0

        # Prefer root-level files over deeply nested files
        depth_penalty = len(tf.relative_to(vroot).parts) - 1
        score -= 2.0 * depth_penalty
        score += min(len(clean) / 10000.0, 10.0)
        # Negate relative path string via tuple comparison fallback for deterministic tie-breaking
        return (score, tf.relative_to(vroot).as_posix())

    best_main = max(tex_files, key=lambda p: (_score_candidate(p)[0], -len(p.relative_to(vroot).as_posix())))
    plain_tex_fallback = doc_classes[best_main] is None and not has_begin_doc[best_main]

    # 4. Recursive expansion along compilation path with cycle & traversal protection
    used_files: List[str] = []
    used_set: Set[Path] = set()
    missing_includes: List[str] = []
    cycle_detected = False
    traversal_blocked = False
    total_chars = 0

    def _expand(tf: Path, call_stack: Tuple[Path, ...], is_root: bool) -> str:
        nonlocal cycle_detected, traversal_blocked, total_chars
        if len(call_stack) > MAX_INCLUDE_DEPTH or total_chars >= MAX_EXPANDED_CHARS:
            return ""
        if tf not in used_set:
            used_set.add(tf)
            used_files.append(tf.relative_to(vroot).as_posix())

        text = cleaned_map[tf]
        # Child file using `subfiles` package has its own \documentclass / \begin{document}...\end{document}
        if not is_root and has_begin_doc[tf]:
            _, text, _ = extract_document_parts(text)

        directives = extract_include_directives(text)
        if not directives:
            total_chars += len(text)
            return text

        chunks: List[str] = []
        cursor = 0
        for start, end, cmd, arg1, arg2 in directives:
            chunks.append(text[cursor:start])
            target, blocked = resolve_include_target(vroot, tf.parent, cmd, arg1, arg2)
            if blocked:
                traversal_blocked = True
            if target is None or target not in cleaned_map:
                miss_label = f"{arg1}/{arg2}" if arg2 else arg1
                if miss_label not in missing_includes:
                    missing_includes.append(miss_label)
            elif target in call_stack:
                cycle_detected = True
            else:
                sep = "\n\n" if cmd in {"include", "includefrom"} else "\n"
                chunks.append(sep + _expand(target, call_stack + (target,), is_root=False) + sep)
            cursor = end
        chunks.append(text[cursor:])
        joined = "".join(chunks)
        total_chars += len(joined)
        return joined

    expanded_full = _expand(best_main, (best_main,), is_root=True)
    preamble, body, _ = extract_document_parts(expanded_full)
    macros = extract_preamble_macros(preamble)
    if macros:
        body = expand_simple_macros(body, macros)

    all_rels = [tf.relative_to(vroot).as_posix() for tf in tex_files]
    orphans = [r for r in all_rels if r not in set(used_files)]
    used_encodings = {r: encodings[r] for r in used_files if r in encodings}

    return ResolvedVersionSource(
        version_dir=version_dir,
        has_tex=True,
        selected_root_file=best_main.relative_to(vroot).as_posix(),
        included_files=used_files,
        ignored_orphan_files=orphans,
        missing_includes=missing_includes,
        encodings_used=used_encodings,
        include_cycle_detected=cycle_detected,
        path_traversal_blocked=traversal_blocked,
        plain_tex_fallback=plain_tex_fallback,
        preamble=preamble,
        body=body,
        expanded_macros_count=len(macros),
    )
