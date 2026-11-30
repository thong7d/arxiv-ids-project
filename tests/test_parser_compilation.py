"""Unit tests for M2 LaTeX scanner, comment stripping, macro expansion, and compilation path detection."""

from pathlib import Path

from ids_arxiv.parser.compilation_path import resolve_compilation_unit
from ids_arxiv.parser.scanner import (
    expand_simple_macros,
    extract_preamble_macros,
    read_balanced_group,
    strip_comments,
)


def test_strip_comments_preserves_escaped_percent_urls_and_verbatim():
    raw = (
        "% Full line comment with \\input{ghost}\n"
        "We achieve 99\\% accuracy \\input{sections/real} % trailing comment \\input{bad}\n"
        "See \\url{https://example.com/a%20b%25c} for details.\n"
        "\\begin{verbatim}\n"
        "100% raw verbatim % not stripped\n"
        "\\end{verbatim}\n"
    )
    cleaned = strip_comments(raw)
    assert "ghost" not in cleaned
    assert "bad" not in cleaned
    assert "99\\% accuracy \\input{sections/real}" in cleaned
    assert "\\url{https://example.com/a%20b%25c}" in cleaned
    assert "100% raw verbatim % not stripped" in cleaned


def test_read_balanced_group_nested_braces():
    s = r"{Title with $\mathcal{O}(n^{2})$ and {nested} text} trailing"
    res = read_balanced_group(s, 0, "{", "}")
    assert res is not None
    inner, end_pos = res
    assert inner == r"Title with $\mathcal{O}(n^{2})$ and {nested} text"
    assert s[end_pos:].strip() == "trailing"


def test_preamble_macro_expansion_does_not_corrupt_prefix_commands():
    preamble = (
        "\\newcommand{\\be}{\\begin{equation}}\n"
        "\\def\\ee{\\end{equation}}\n"
        "\\newcommand{\\norm}[1]{\\left\\|#1\\right\\|}\n"
    )
    macros = extract_preamble_macros(preamble)
    assert "be" in macros and "ee" in macros and "norm" in macros

    body = "\\begin{itemize}\n\\item Let $\\beta > 0$.\n\\be\n\\norm{x} = 1\n\\ee\n\\end{itemize}"
    expanded = expand_simple_macros(body, macros)
    assert "\\begin{itemize}" in expanded
    assert "\\beta > 0" in expanded
    assert "\\begin{equation}\n\\left\\|x\\right\\| = 1\n\\end{equation}" in expanded


def test_compilation_path_root_scoring_orphans_subfiles_cycles_and_traversal(tmp_path: Path):
    vdir = tmp_path / "v1"
    (vdir / "sec").mkdir(parents=True)

    # Main file with braced and unbraced \input
    (vdir / "main.tex").write_text(
        "\\documentclass{article}\n"
        "\\title{Main Study}\n"
        "\\begin{document}\n"
        "\\input{sec/sub}\n"
        "\\input sec/classic\n"
        "% \\input{sec/orphan}\n"
        "\\input{../../outside_secret}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    # Child using subfiles package + cycle back to main
    (vdir / "sec" / "sub.tex").write_text(
        "\\documentclass[../main.tex]{subfiles}\n"
        "\\begin{document}\n"
        "\\section{Included Subfile}\n"
        "Subfile sentence.\n"
        "\\input{main}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    # Latin-1 encoded classic input file
    (vdir / "sec" / "classic.tex").write_bytes(
        "\\section{Schr\xf6dinger Equation}\nClassic input works.\n".encode("latin-1")
    )
    # Orphan & rebuttal files that must NOT be included
    (vdir / "sec" / "orphan.tex").write_text("\\section{Orphan Draft}\nUnused.\n", encoding="utf-8")
    (vdir / "rebuttal.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\nReviewer response.\n\\end{document}\n",
        encoding="utf-8",
    )

    resolved = resolve_compilation_unit(vdir, paper_dir_id="2509-01047")
    assert resolved.has_tex is True
    assert resolved.selected_root_file == "main.tex"
    assert set(resolved.included_files) == {"main.tex", "sec/sub.tex", "sec/classic.tex"}
    assert set(resolved.ignored_orphan_files) == {"rebuttal.tex", "sec/orphan.tex"}
    assert resolved.include_cycle_detected is True
    assert resolved.path_traversal_blocked is True
    assert resolved.encodings_used["sec/classic.tex"] in {"cp1252", "latin-1"}
    assert "Included Subfile" in resolved.body
    assert "Classic input works." in resolved.body
    assert "Orphan Draft" not in resolved.body
    assert "Reviewer response." not in resolved.body


def test_plain_tex_fallback_without_documentclass(tmp_path: Path):
    vdir = tmp_path / "v1"
    vdir.mkdir()
    (vdir / "notes.tex").write_text(
        "\\section{Plain TeX Heading}\nA plain TeX mathematical note.\n\\bye\n",
        encoding="utf-8",
    )
    resolved = resolve_compilation_unit(vdir)
    assert resolved.has_tex is True
    assert resolved.plain_tex_fallback is True
    assert "A plain TeX mathematical note." in resolved.body
    assert "\\bye" not in resolved.body
