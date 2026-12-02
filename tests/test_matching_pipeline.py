"""Comprehensive unit and integration tests for Milestone 3 Reference Matching pipeline."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ids_arxiv.exporter import export_student_dataset
from ids_arxiv.matching.cleaning import (
    clean_title,
    extract_arxiv_id,
    extract_surname,
    extract_year,
    normalize_doi,
)
from ids_arxiv.matching.data_loader import (
    generate_candidate_pairs,
    iter_matching_papers,
)
from ids_arxiv.matching.evaluation import compute_mrr_at_k, reciprocal_ranks
from ids_arxiv.matching.features import ALL_FEATURE_COLUMNS, FEATURE_GROUPS
from ids_arxiv.matching.models import rank_top5_predictions
from ids_arxiv.matching.pipeline import (
    run_export_manual_stage,
    run_labeling_stage,
    run_training_stage,
)
from ids_arxiv.validator import validate_parquet_tables


def _create_synthetic_corpus(tmp_path: Path, student_id: str = "23120358", num_papers: int = 10):
    """Create a realistic synthetic M1 + M2 corpus for student 23120358 (2509.01047..2509.06046)."""
    raw_dir = tmp_path / "raw"
    proc_dir = tmp_path / "processed"
    raw_dir.mkdir(parents=True)
    proc_dir.mkdir(parents=True)

    base_refs = [
        (
            "1706.03762",
            "Attention Is All You Need",
            ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"],
            2017,
            "10.48550/arXiv.1706.03762",
        ),
        (
            "1810.04805",
            "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
            ["Jacob Devlin", "Ming-Wei Chang", "Kenton Lee"],
            2018,
            "10.18653/v1/N19-1423",
        ),
        (
            "2005.14165",
            "Language Models are Few-Shot Learners",
            ["Tom Brown", "Benjamin Mann", "Nick Ryder"],
            2020,
            "",
        ),
        (
            "1512.03385",
            "Deep Residual Learning for Image Recognition",
            ["Kaiming He", "Xiangyu Zhang", "Shaoqing Ren"],
            2015,
            "10.1109/CVPR.2016.90",
        ),
        (
            "1412.6980",
            "Adam: A Method for Stochastic Optimization",
            ["Diederik P. Kingma", "Jimmy Ba"],
            2014,
            "",
        ),
        (
            "2010.11929",
            "An Image is Worth 16x16 Words: Transformers for Image Recognition at Scale",
            ["Alexey Dosovitskiy", "Lucas Beyer", "Alexander Kolesnikov"],
            2020,
            "",
        ),
    ]

    paper_ids = []
    for idx in range(num_papers):
        aid_dot = f"2509.{1050 + idx:05d}"
        aid_dir = aid_dot.replace(".", "-")
        paper_ids.append(aid_dot)

        # Raw M1 directory
        rdir = raw_dir / aid_dir
        rdir.mkdir(parents=True)
        (rdir / "metadata.json").write_text(
            json.dumps(
                {
                    "title": f"Synthetic Study on Citation Matching {idx}",
                    "authors": ["Alice Nguyen", "Bob Tran"],
                    "submission_date": "2025-09-05T00:00:00Z",
                    "revised_dates": ["2025-09-05T00:00:00Z"],
                    "venue": None,
                }
            ),
            encoding="utf-8",
        )
        refs_payload = {}
        for ref_id, rtitle, rauths, ryear, rdoi in base_refs:
            refs_payload[ref_id.replace(".", "-")] = {
                "arxiv_id": ref_id,
                "title": rtitle,
                "authors": rauths,
                "year": ryear,
                "submission_date": f"{ryear}-06-01T00:00:00Z",
                "s2_id": f"s2_{ref_id}",
                "doi": rdoi,
            }
        (rdir / "references.json").write_text(json.dumps(refs_payload), encoding="utf-8")

        # Processed M2 directory
        pdir = proc_dir / aid_dir
        pdir.mkdir(parents=True)
        bib_entries = [
            {
                "citation_key": f"{aid_dir}_vaswani2017",
                "entry_type": "inproceedings",
                "title": "{Attention} Is All You Need",
                "authors": ["Vaswani, Ashish", "Shazeer, Noam"],
                "year": 2017,
                "doi": "https://doi.org/10.48550/arXiv.1706.03762",
                "journal": "NeurIPS",
                "url": "",
            },
            {
                "citation_key": f"{aid_dir}_devlin2018",
                "entry_type": "article",
                "title": "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
                "authors": ["Jacob Devlin", "Ming-Wei Chang"],
                "year": 2019,
                "doi": "",
                "journal": "NAACL",
                "url": "https://arxiv.org/abs/1810.04805",
            },
            {
                "citation_key": f"{aid_dir}_brown2020",
                "entry_type": "inproceedings",
                "title": "Language Models are Few-Shot Learners",
                "authors": ["Tom Brown", "Benjamin Mann"],
                "year": 2020,
                "doi": "",
                "journal": "NeurIPS",
                "url": "",
            },
            {
                "citation_key": f"{aid_dir}_he2015",
                "entry_type": "inproceedings",
                "title": "Deep Residual Learning for Image Recognition",
                "authors": ["Kaiming He", "Xiangyu Zhang"],
                "year": 2016,
                "doi": "",
                "journal": "CVPR",
                "url": "",
            },
            {
                "citation_key": f"{aid_dir}_kingma2014",
                "entry_type": "article",
                "title": "Adam: A Method for Stochastic Optimization",
                "authors": ["Diederik Kingma", "Jimmy Ba"],
                "year": 2015,
                "doi": "",
                "journal": "ICLR",
                "url": "",
            },
            {
                "citation_key": f"{aid_dir}_nonarxiv_book",
                "entry_type": "book",
                "title": "Elements of Statistical Learning: Data Mining, Inference, and Prediction",
                "authors": ["Trevor Hastie", "Robert Tibshirani"],
                "year": 2009,
                "doi": "",
                "journal": "Springer",
                "url": "",
            },
        ]
        (pdir / "bibtex_entries.json").write_text(json.dumps(bib_entries), encoding="utf-8")
        (pdir / "refs.bib").write_text(
            f"@inproceedings{{{aid_dir}_vaswani2017,\n  title={{Attention Is All You Need}},\n  author={{Vaswani, Ashish}},\n  year={{2017}}\n}}\n",
            encoding="utf-8",
        )
        (pdir / "hierarchy.json").write_text(
            json.dumps(
                {
                    "elements": {
                        f"{aid_dir}#root_v1": "Version 1 root",
                        f"{aid_dir}#sec_intro": "Introduction",
                        f"{aid_dir}#sent_1": f"Transformers \\cite{{{aid_dir}_vaswani2017}} and \\cite{{{aid_dir}_devlin2018}}.",
                    },
                    "hierarchy": {
                        "1": {
                            f"{aid_dir}#sec_intro": f"{aid_dir}#root_v1",
                            f"{aid_dir}#sent_1": f"{aid_dir}#sec_intro",
                        }
                    },
                    "element_kinds": {
                        f"{aid_dir}#root_v1": "document",
                        f"{aid_dir}#sec_intro": "section",
                        f"{aid_dir}#sent_1": "sentence",
                    },
                }
            ),
            encoding="utf-8",
        )
        # Provide parse_status.json for even papers, omit for odd to verify hierarchy.json fallback
        if idx % 2 == 0:
            (pdir / "parse_status.json").write_text(
                json.dumps(
                    {
                        "citation_contexts": {
                            f"{aid_dir}_vaswani2017": {
                                "frequency": 3,
                                "first_depth": 2,
                                "section_titles": ["Introduction", "Related Work"],
                                "min_normalized_position": 0.12,
                            },
                            f"{aid_dir}_devlin2018": {
                                "frequency": 2,
                                "first_depth": 2,
                                "section_titles": ["Related Work"],
                                "min_normalized_position": 0.25,
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

    return raw_dir, proc_dir, paper_ids


def test_cleaning_helpers():
    assert clean_title(r"{\textbf{BERT}: Pre-training of M\"{o}dels!}") == "bert pre training of models"
    assert extract_surname("Vaswani, Ashish") == "vaswani"
    assert extract_surname("Laurens van der Maaten") == "der maaten"
    assert extract_surname("Kaiming He") == "he"
    assert normalize_doi("https://doi.org/10.1109/CVPR.2016.90.") == "10.1109/cvpr.2016.90"
    assert extract_arxiv_id("https://arxiv.org/abs/1706.03762v5") == "1706.03762"
    assert extract_arxiv_id("arXiv:hep-th/9901001v2") == "hep-th/9901001"
    assert extract_year(None, "2018-10-11T18:00:00Z") == 2018


def test_mrr_at_5_known_answer_with_null_groundtruth():
    df = pd.DataFrame(
        [
            # Rank 1 -> RR = 1.0
            {
                "arxiv_id": "2509.01050",
                "citation_key": "k1",
                "groundtruth_arxiv_id": "1706.03762",
                "cand_1": "1706.03762",
                "cand_2": "1810.04805",
                "cand_3": None,
                "cand_4": None,
                "cand_5": None,
            },
            # Rank 3 -> RR = 1/3
            {
                "arxiv_id": "2509.01050",
                "citation_key": "k2",
                "groundtruth_arxiv_id": "2005.14165",
                "cand_1": "1706.03762",
                "cand_2": "1810.04805",
                "cand_3": "2005.14165",
                "cand_4": None,
                "cand_5": None,
            },
            # Outside Top-5 -> RR = 0.0
            {
                "arxiv_id": "2509.01050",
                "citation_key": "k3",
                "groundtruth_arxiv_id": "1512.03385",
                "cand_1": "1706.03762",
                "cand_2": "1810.04805",
                "cand_3": "2005.14165",
                "cand_4": "1412.6980",
                "cand_5": "2010.11929",
            },
            # Groundtruth is None -> RR = 0.0 (MUST stay in denominator!)
            {
                "arxiv_id": "2509.01050",
                "citation_key": "k4",
                "groundtruth_arxiv_id": None,
                "cand_1": "1706.03762",
                "cand_2": None,
                "cand_3": None,
                "cand_4": None,
                "cand_5": None,
            },
        ]
    )
    rr = reciprocal_ranks(df, k=5)
    assert np.allclose(rr, [1.0, 1.0 / 3.0, 0.0, 0.0])
    metrics = compute_mrr_at_k(df, k=5)
    assert metrics["total_queries"] == 4
    assert metrics["positive_groundtruth_queries"] == 3
    assert metrics["mrr_at_5"] == pytest.approx((1.0 + 1.0 / 3.0) / 4.0, abs=1e-5)
    assert metrics["recall_at_1"] == pytest.approx(0.25, abs=1e-5)
    assert metrics["recall_at_5"] == pytest.approx(0.50, abs=1e-5)


def test_deterministic_tie_break_and_fewer_than_5_candidates():
    pairs = pd.DataFrame(
        [
            {"arxiv_id": "2509.01050", "citation_key": "k1", "ref_arxiv_id": "2005.14165"},
            {"arxiv_id": "2509.01050", "citation_key": "k1", "ref_arxiv_id": "1706.03762"},
            {"arxiv_id": "2509.01050", "citation_key": "k1", "ref_arxiv_id": "1810.04805"},
        ]
    )
    scores = np.array([0.5, 0.5, 0.5], dtype=np.float64)
    entries = pd.DataFrame(
        [
            {
                "arxiv_id": "2509.01050",
                "owner_student_id": "23120358",
                "partition": "test",
                "label_source": "manual",
                "citation_key": "k1",
                "groundtruth_arxiv_id": "1706.03762",
            },
            {
                "arxiv_id": "2509.01050",
                "owner_student_id": "23120358",
                "partition": "test",
                "label_source": "manual",
                "citation_key": "k_empty",
                "groundtruth_arxiv_id": None,
            },
        ]
    )
    preds = rank_top5_predictions(pairs, scores, entries, partition="test")
    row0 = preds.iloc[0]
    assert [row0["cand_1"], row0["cand_2"], row0["cand_3"]] == ["1706.03762", "1810.04805", "2005.14165"]
    assert pd.isna(row0["cand_4"]) and pd.isna(row0["cand_5"])
    row1 = preds.iloc[1]
    assert all(pd.isna(row1[f"cand_{k}"]) for k in range(1, 6))


def test_end_to_end_m3_pipeline_and_6table_hf_export(tmp_path):
    raw_dir, proc_dir, _ = _create_synthetic_corpus(tmp_path, student_id="23120358", num_papers=10)

    # Verify full m x n candidate generation & hierarchy fallback
    papers = list(iter_matching_papers(raw_dir, proc_dir, student_id="23120358"))
    assert len(papers) == 10
    assert len(generate_candidate_pairs(papers[0])) == 6 * 6
    assert any(ctx.frequency > 0 for ctx in papers[1].citation_contexts.values())

    # 1. Export manual template (5 papers)
    manual_dir = tmp_path / "m3_manual"
    tmpl = run_export_manual_stage(
        raw_dir=raw_dir,
        processed_dir=proc_dir,
        output_dir=manual_dir,
        student_id="23120358",
        num_papers=5,
        min_entries_per_paper=5,
        random_state=42,
    )
    assert tmpl["num_papers"] == 5
    csv_path = Path(tmpl["csv_path"])
    assert csv_path.is_file()

    # Simulate human filling groundtruth_arxiv_id (including null for non-arXiv book)
    df_manual = pd.read_csv(csv_path, dtype=str)
    gt_vals = []
    for _, r in df_manual.iterrows():
        ck = str(r["citation_key"])
        if "vaswani" in ck:
            gt_vals.append("1706.03762")
        elif "devlin" in ck:
            gt_vals.append("1810.04805")
        elif "brown" in ck:
            gt_vals.append("2005.14165")
        elif "he2015" in ck:
            gt_vals.append("1512.03385")
        elif "kingma" in ck:
            gt_vals.append("1412.6980")
        else:
            gt_vals.append("null")
    df_manual["groundtruth_arxiv_id"] = gt_vals
    filled_csv = manual_dir / "manual_labels_23120358.csv"
    df_manual.to_csv(filled_csv, index=False, encoding="utf-8-sig")

    # 2. Build labels + auto-labels + leakage-free publication splits
    labels_dir = tmp_path / "m3_labels"
    label_summary = run_labeling_stage(
        raw_dir=raw_dir,
        processed_dir=proc_dir,
        manual_files=[filled_csv],
        output_dir=labels_dir,
        student_id="23120358",
        auto_ratio=1.0,
        min_auto_papers_per_student=5,
        random_state=42,
    )
    split_m = label_summary["split_manifest"]
    assert split_m["totals"]["test"] == 2  # 1 manual + 1 auto
    assert split_m["totals"]["valid"] == 2  # 1 manual + 1 auto
    assert split_m["totals"]["train"] == 6

    # 3. Train all 5 models, evaluate MRR@5, run ablation & error analysis, export predictions
    models_dir = tmp_path / "m3_models"
    report = run_training_stage(
        raw_dir=raw_dir,
        processed_dir=proc_dir,
        labels_path=Path(label_summary["labels_path"]),
        output_dir=models_dir,
        config_path=Path("configs/model.yaml"),
        student_id="23120358",
    )
    assert len(report["model_comparison"]) == 5
    assert len(report["feature_ablation"]) == 4
    assert report["test_metrics"]["pooled"]["mrr_at_5"] > 0.7
    assert (models_dir / "best_model.joblib").is_file()
    assert (models_dir / "evaluation_report.json").is_file()
    assert (models_dir / "feature_ablation.csv").is_file()
    assert (models_dir / "error_analysis.csv").is_file()
    assert (models_dir / "plots" / "model_comparison_mrr.png").is_file()
    pred_student_path = Path(report["student_predictions_parquet"]["23120358"])
    assert pred_student_path.is_file()

    # Check feature columns completeness
    feat_df = pd.read_parquet(models_dir / "features_train.parquet")
    for col in ALL_FEATURE_COLUMNS:
        assert col in feat_df.columns
    assert set(FEATURE_GROUPS.keys()) == {"title", "author", "temporal", "identifier", "hierarchy"}

    # 4. Export all 6 HF Parquet tables and validate
    hf_out = tmp_path / "hf_export_23120358"
    export_summary = export_student_dataset(
        student_id="23120358",
        raw_dir=raw_dir,
        processed_dir=proc_dir,
        predictions_path=pred_student_path,
        output_dir=hf_out,
        members_config=Path("configs/members.csv"),
    )
    assert export_summary["tables"]["papers"]["rows"] == 10
    assert export_summary["tables"]["predictions"]["rows"] == 10 * 6
    assert export_summary["tables"]["bibtex"]["rows"] == 10 * 6

    check = validate_parquet_tables(
        hf_out, student_id="23120358", members_config=Path("configs/members.csv")
    )
    assert check["valid"], f"HF 6-table validation failed: {check}"
