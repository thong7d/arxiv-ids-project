"""End-to-end & edge-case tests for Dual-Stack hierarchy, math normalization, Merkle dedup, and 6-table Parquet export."""

import json
from pathlib import Path

import pyarrow.parquet as pq
from typer.testing import CliRunner

from ids_arxiv.cli import app
from ids_arxiv.exporter import export_student_dataset
from ids_arxiv.parser import parse_publication, run_parsing_pipeline
from ids_arxiv.parser.m2_report import (
    m2_benchmark_table,
    m2_coverage_table,
    m2_dedup_table,
    m2_elements_and_depth_figure,
    make_m2_snapshot,
    summarize_owner_processed,
)
from ids_arxiv.validator import validate_parquet_tables, validate_processed_paper


def test_dual_stack_list_isolation_math_traps_repeated_sentences_and_empty_versions(tmp_path: Path):
    raw_paper = tmp_path / "raw" / "2509-01050"
    v1 = raw_paper / "v1"
    v2 = raw_paper / "v2"
    v1.mkdir(parents=True)
    v2.mkdir(parents=True)

    (raw_paper / "metadata.json").write_text(
        json.dumps(
            {
                "title": "Fallback Title",
                "authors": ["Alice Smith"],
                "submission_date": "2025-09-01T00:00:00Z",
                "revised_dates": [],
                "venue": None,
            }
        ),
        encoding="utf-8",
    )
    # v3 was withdrawn (HTTP 404), v4 is PDF-only
    (raw_paper / "crawl_status.json").write_text(
        json.dumps(
            {
                "expected_versions": [1, 2, 3, 4],
                "versions": [
                    {"version": 1, "state": "downloaded", "success": True},
                    {"version": 2, "state": "downloaded", "success": True},
                    {"version": 3, "state": "not_found", "success": False},
                    {"version": 4, "state": "pdf_only", "is_pdf_only": True, "success": True},
                ],
            }
        ),
        encoding="utf-8",
    )

    v1_tex = r"""
    \documentclass{article}
    \begin{document}
    \title{Version One Title}
    \section{Main Results}
    Cost is \$100 for e.g. Fig. 1 with $\pi \approx 3.14$ and \(x + y = 1\).\\[4pt]
    Next sentence after line-break spacing\footnote{Footnote sentence here.} stays intact \cite{ref_a}.
    \begin{itemize}
      \item First list point.
      \item Second list point.
    \end{itemize}
    Sentence right after itemize MUST attach to section, not item!
    \begin{theorem}[Convergence]
    Proof.
    \end{theorem}
    \begin{lemma}
    Proof.
    \end{lemma}
    \[
      E = mc^2 \label{eq:einstein}
    \]
    \begin{align}
      a &= b + c \nonumber \\
      d &= e + f
    \end{align}
    \section*{Acknowledgements}
    Thanks to the lab.
    \appendix
    \section{Proof Details}
    Appendix sentence here.
    \begin{thebibliography}{9}
    \bibitem{ref_a} A. Author, "Unified Reference Title", Journal, 2024, doi:10.1000/xyz.1.
    \end{thebibliography}
    \end{document}
    """

    # v2 renames citation key ref_a -> ref_b (same DOI!), keeps identical sentence & list, updates title
    v2_tex = v1_tex.replace("Version One Title", "Version Two Updated Title").replace(
        "ref_a", "ref_b"
    )
    (v1 / "main.tex").write_text(v1_tex, encoding="utf-8")
    (v2 / "main.tex").write_text(v2_tex, encoding="utf-8")

    out_paper = tmp_path / "processed" / "2509-01050"
    status = parse_publication(raw_paper, out_paper, resume=False)
    assert status["success"] is True
    assert status["version_states"] == {
        "1": "parsed",
        "2": "parsed",
        "3": "not_found_404",
        "4": "pdf_only",
    }
    assert status["rewritten_cite_count"] >= 1  # ref_b in v2 rewritten to canonical ref_a!
    assert "ref_a" in status["citation_contexts"]
    # Frequency reflects single-version occurrences (1), NOT multiplied by 2 versions!
    assert status["citation_contexts"]["ref_a"]["frequency"] == 1

    val = validate_processed_paper(out_paper)
    assert val["valid"], f"Validation errors: {val['errors']}"

    hdata = json.loads((out_paper / "hierarchy.json").read_text(encoding="utf-8"))
    elements = hdata["elements"]
    ekinds = hdata["element_kinds"]
    h_v1 = hdata["hierarchy"]["1"]
    h_v2 = hdata["hierarchy"]["2"]

    # Empty versions 3 and 4 preserved as {}
    assert hdata["hierarchy"]["3"] == {}
    assert hdata["hierarchy"]["4"] == {}

    # Verify post-itemize sentence is child of Section 'Main Results', NOT child of 'item'!
    post_list_eid = next(
        eid for eid, txt in elements.items() if "Sentence right after itemize" in txt
    )
    parent_eid = h_v1[post_list_eid]
    assert ekinds[parent_eid] == "section"
    assert elements[parent_eid] == "Main Results"

    # Verify currency \$100 and inline math $x + y = 1$ normalized & abbreviations not split
    cost_sents = [txt for txt in elements.values() if "$100" in txt]
    assert len(cost_sents) == 1
    assert "$x + y = 1$" in cost_sents[0]
    assert "$\\pi \\approx 3.14$" in cost_sents[0]

    # Verify citation key rename allowed cross-version sentence deduplication!
    cite_sents = [eid for eid, txt in elements.items() if "stays intact \\cite{ref_a}." in txt]
    assert len(cite_sents) == 1
    assert cite_sents[0] in h_v1 and cite_sents[0] in h_v2

    # Verify two identical "Proof." sentences in v1 got distinct occurrence IDs and both kept edges!
    proof_eids = [eid for eid, txt in elements.items() if txt == "Proof." and ekinds[eid] == "sentence"]
    assert len(proof_eids) == 2
    assert all(peid in h_v1 and peid in h_v2 for peid in proof_eids)

    # Verify block formulas normalized to \begin{equation}...\end{equation} (and align wrapped in aligned)
    formulas = [txt for eid, txt in elements.items() if ekinds[eid] == "formula"]
    assert len(formulas) == 2
    assert all(
        f.startswith("\\begin{equation}\n") and f.endswith("\n\\end{equation}") for f in formulas
    )
    assert any("\\begin{aligned}" in f for f in formulas)

    # Verify Acknowledgements & Appendix included, Bibliography excluded
    sec_titles = {txt for eid, txt in elements.items() if ekinds[eid] == "section"}
    assert "Acknowledgements" in sec_titles
    assert "Proof Details" in sec_titles
    assert "References" not in sec_titles
    assert not any("Unified Reference Title" in txt for txt in elements.values())


def test_synthetic_fixture_cli_exporter_and_m2_report_end_to_end(tmp_path: Path):
    import shutil

    import matplotlib
    matplotlib.use("Agg")

    raw_root = tmp_path / "raw"
    shutil.copytree(Path("tests/fixtures/synthetic_paper"), raw_root / "2509-01047")

    proc_root = tmp_path / "processed"
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "parse",
            "--input",
            str(raw_root),
            "--output",
            str(proc_root),
            "--student-id",
            "23120358",
        ],
    )
    assert res.exit_code == 0, res.output

    # Verify resume cache hit on second run
    summary_resumed = run_parsing_pipeline(
        input_dir=raw_root,
        output_dir=proc_root,
        student_id="23120358",
        resume=True,
    )
    assert summary_resumed["cache_hits"] == 1

    # Verify CLI validate --stage processed passes
    val_cli = runner.invoke(app, ["validate", "--stage", "processed", "--path", str(proc_root)])
    assert val_cli.exit_code == 0, val_cli.output

    # Verify cross-version full-text deduplication on synthetic_paper
    hdata = json.loads((proc_root / "2509-01047" / "hierarchy.json").read_text(encoding="utf-8"))
    shared_sent = [
        eid
        for eid, txt in hdata["elements"].items()
        if txt == "Deep learning has revolutionized artificial intelligence in recent decades."
    ]
    assert len(shared_sent) == 1
    assert shared_sent[0] in hdata["hierarchy"]["1"]
    assert shared_sent[0] in hdata["hierarchy"]["2"]

    # Verify table became kind == 'figure' without [htpb], \centering, \hline
    figs = [txt for eid, txt in hdata["elements"].items() if hdata["element_kinds"][eid] == "figure"]
    assert len(figs) == 1
    assert "[htpb]" not in figs[0]
    assert "\\centering" not in figs[0]
    assert "\\hline" not in figs[0]

    # Export to 6-table Hugging Face Parquet dataset & validate
    hf_dir = tmp_path / "hf_export"
    exp_summary = export_student_dataset(
        student_id="23120358",
        raw_dir=raw_root,
        processed_dir=proc_root,
        output_dir=hf_dir,
        members_config=Path("configs/members.csv"),
    )
    assert exp_summary["tables"]["papers"]["rows"] == 1
    assert exp_summary["tables"]["elements"]["rows"] == len(hdata["elements"])
    assert exp_summary["tables"]["bibtex"]["rows"] == 2

    hf_val = validate_parquet_tables(
        hf_dir,
        student_id="23120358",
        members_config=Path("configs/members.csv"),
    )
    assert hf_val["valid"], f"Parquet validation failed: {hf_val}"

    t_elem = pq.read_table(hf_dir / "data" / "elements" / "part-00000.parquet")
    assert {"document", "section", "list", "item", "sentence", "formula", "figure"}.issubset(
        set(t_elem["kind"].to_pylist())
    )

    # Verify M2 report tables and dynamic figure build cleanly
    owner_sum = summarize_owner_processed("23120358", proc_root, expected_count=1)
    snap = make_m2_snapshot({"23120358": owner_sum})
    cov_df = m2_coverage_table(snap)
    ded_df = m2_dedup_table(snap)
    ben_df = m2_benchmark_table(snap)
    assert len(cov_df) == 3 and len(ded_df) == 3 and len(ben_df) == 3
    fig = m2_elements_and_depth_figure(snap)
    assert fig is not None
    import matplotlib.pyplot as plt

    plt.close(fig)

    from ids_arxiv.parser.m2_report import (
        interactive_m2_dedup_html,
        interactive_m2_elements_depth_html,
    )

    dedup_html = interactive_m2_dedup_html(snap, hide_student_id=True)
    ed_html = interactive_m2_elements_depth_html(snap, hide_student_id=True)
    assert "ids13-m2-dedup-widget" in dedup_html and "23120358" not in dedup_html
    assert "ids13-m2-ed-widget" in ed_html and "23120358" not in ed_html


def test_multiprocess_isolated_workers_and_stray_dollar_protection(tmp_path: Path):
    raw_root = tmp_path / "raw"
    for idx in range(4):
        pdir = raw_root / f"2509-0105{idx}"
        (pdir / "v1").mkdir(parents=True)
        # Include an unclosed stray '$' in paragraph 1 and another stray '$' in paragraph 3
        # to verify intervening paragraph 2 is NEVER swallowed!
        (pdir / "v1" / "main.tex").write_text(
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{Intro}\n"
            "Paragraph one has a stray dollar sign $ right here.\n\n"
            "Middle paragraph must stay completely intact and visible.\n\n"
            "Paragraph three has another stray $ sign.\n"
            "\\end{document}\n",
            encoding="utf-8",
        )

    proc_root = tmp_path / "processed"
    summary = run_parsing_pipeline(
        input_dir=raw_root,
        output_dir=proc_root,
        student_id="23120358",
        resume=False,
        workers=2,
        paper_timeout=30.0,
    )
    assert summary["processed_publications"] == 4
    assert summary["success_publications"] == 4

    hdata = json.loads((proc_root / "2509-01050" / "hierarchy.json").read_text(encoding="utf-8"))
    assert any("Middle paragraph must stay completely intact" in v for v in hdata["elements"].values())

