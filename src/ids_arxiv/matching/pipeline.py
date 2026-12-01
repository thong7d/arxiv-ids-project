"""End-to-end Milestone 3 pipeline orchestrator (labeling, feature extraction, training, predictions)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import joblib
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from ..schemas.parquet import PREDICTIONS_ARROW_SCHEMA
from ..storage import atomic_json
from .data_loader import PaperMatchingData, iter_matching_papers
from .evaluation import (
    analyze_errors,
    compute_mrr_at_k,
    evaluate_predictions_breakdown,
    generate_poster_plots,
    run_feature_ablation,
)
from .features import ALL_FEATURE_COLUMNS, PairFeatureExtractor
from .labeling import (
    build_publication_splits,
    export_manual_labeling_template,
    generate_auto_labels,
    load_manual_labels,
)
from .models import build_candidate_models, fit_model, rank_top5_predictions, score_pairs


def load_model_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load Milestone 3 YAML configuration with safe defaults."""
    defaults: Dict[str, Any] = {
        "random_state": 42,
        "manual_labeling": {
            "num_papers_per_student": 6,
            "min_papers_per_student": 5,
            "min_entries_per_paper": 20,
            "min_entries_per_student": 100,
        },
        "auto_labeling": {
            "auto_ratio": 0.10,
            "min_auto_papers_per_student": 500,
            "title_sim_threshold": 0.95,
        },
        "features": {
            "max_word_features": 20000,
            "max_char_features": 30000,
        },
        "models": {
            "logistic_regression": {"C": 1.0, "max_iter": 1000},
            "random_forest": {"n_estimators": 200, "max_depth": 14, "min_samples_leaf": 5},
            "hist_gradient_boosting": {
                "max_iter": 200,
                "max_depth": 8,
                "learning_rate": 0.05,
                "l2_regularization": 1.0,
            },
        },
    }
    if config_path is not None and config_path.is_file():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        for k, v in loaded.items():
            if isinstance(v, dict) and isinstance(defaults.get(k), dict):
                defaults[k].update(v)
            else:
                defaults[k] = v
    return defaults


def write_predictions_parquet(predictions_df: pd.DataFrame, output_path: Path) -> int:
    """Write predictions DataFrame strictly conforming to PREDICTIONS_ARROW_SCHEMA."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for _, r in predictions_df.iterrows():
        rows.append(
            {
                "arxiv_id": str(r["arxiv_id"]),
                "partition": str(r["partition"]),
                "citation_key": str(r["citation_key"]),
                "groundtruth_arxiv_id": (
                    None if pd.isna(r["groundtruth_arxiv_id"]) else str(r["groundtruth_arxiv_id"])
                ),
                "cand_1": None if pd.isna(r["cand_1"]) else str(r["cand_1"]),
                "cand_2": None if pd.isna(r["cand_2"]) else str(r["cand_2"]),
                "cand_3": None if pd.isna(r["cand_3"]) else str(r["cand_3"]),
                "cand_4": None if pd.isna(r["cand_4"]) else str(r["cand_4"]),
                "cand_5": None if pd.isna(r["cand_5"]) else str(r["cand_5"]),
            }
        )
    if rows:
        table = pa.Table.from_pylist(rows, schema=PREDICTIONS_ARROW_SCHEMA)
    else:
        empty_cols = {name: [] for name in PREDICTIONS_ARROW_SCHEMA.names}
        table = pa.Table.from_pydict(empty_cols, schema=PREDICTIONS_ARROW_SCHEMA)
    tmp = output_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(output_path)
    return table.num_rows


def run_export_manual_stage(
    raw_dir: Path,
    processed_dir: Path,
    output_dir: Path,
    student_id: str,
    members_config: Path = Path("configs/members.csv"),
    num_papers: int = 6,
    min_entries_per_paper: int = 20,
    min_refs_per_paper: int = 5,
    random_state: int = 42,
    export_excel: bool = True,
) -> Dict[str, Any]:
    """Export manual labeling CSV/Excel templates for a student.

    Fast SSD-first selection: scans processed_dir (SSD) for papers with >= min_entries_per_paper
    first, shuffles deterministically, and ONLY reads raw_dir/references.json from Google Drive
    for candidate papers until `num_papers` are collected (~3 seconds instead of 5,000 Drive RPCs).
    """
    import random

    from ..discovery import load_members, to_arxiv_id
    from .data_loader import _find_paper_dir, load_bibtex_entries, load_references

    members = load_members(members_config)
    member = next((m for m in members if m.student_id == str(student_id)), None)
    if member is None:
        raise ValueError(f"Unknown student_id: {student_id}")

    # 1. Fast scan on local SSD processed_dir (no Drive FUSE reads yet)
    ssd_candidates: List[tuple[str, Path, list]] = []
    if processed_dir.is_dir():
        for entry in sorted(processed_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            aid = to_arxiv_id(entry.name)
            if not member.contains(aid):
                continue
            bibs = load_bibtex_entries(entry)
            if len(bibs) >= min_entries_per_paper:
                ssd_candidates.append((aid, entry, bibs))

    rng = random.Random(random_state)
    rng.shuffle(ssd_candidates)

    # 2. Only read references.json from raw_dir (Drive) for shuffled candidates until we have enough
    selected_papers: List[PaperMatchingData] = []
    fallback_papers: List[PaperMatchingData] = []
    for aid, _proc_pdir, bibs in ssd_candidates:
        raw_pdir = _find_paper_dir(raw_dir, aid)
        refs = load_references(raw_pdir) if raw_pdir is not None else []
        pdata = PaperMatchingData(
            arxiv_id=aid,
            owner_student_id=str(student_id),
            bib_entries=bibs,
            references=refs,
            citation_contexts={},
        )
        if len(refs) >= min_refs_per_paper:
            selected_papers.append(pdata)
            if len(selected_papers) >= num_papers:
                break
        elif len(fallback_papers) < num_papers:
            fallback_papers.append(pdata)

    if len(selected_papers) < num_papers:
        for p in fallback_papers:
            if len(selected_papers) >= num_papers:
                break
            selected_papers.append(p)

    return export_manual_labeling_template(
        papers=selected_papers,
        output_dir=output_dir,
        student_id=student_id,
        num_papers=num_papers,
        min_entries_per_paper=min_entries_per_paper,
        min_refs_per_paper=min_refs_per_paper,
        random_state=random_state,
        export_excel=export_excel,
    )


def run_labeling_stage(
    raw_dir: Path,
    processed_dir: Path,
    manual_files: Sequence[Path],
    output_dir: Path,
    members_config: Path = Path("configs/members.csv"),
    student_id: Optional[str] = None,
    auto_ratio: float = 0.10,
    min_auto_papers_per_student: int = 500,
    title_sim_threshold: float = 0.95,
    strict_manual_counts: bool = False,
    random_state: int = 42,
) -> Dict[str, Any]:
    """Load manual labels, run high-precision auto-labeling, and build publication splits.

    Optimized for Google Colab Drive FUSE: scans processed_dir (SSD) first, then only reads
    raw_dir/references.json from Drive for manual papers + shuffled auto candidates (~550 reads
    instead of 5,000).
    """
    import math
    import random

    from ..discovery import load_members, to_arxiv_id
    from .data_loader import _find_paper_dir, _owner_for_id, load_bibtex_entries, load_references

    output_dir.mkdir(parents=True, exist_ok=True)
    members = load_members(members_config)
    if student_id is not None:
        members = [m for m in members if m.student_id == str(student_id)]
        if not members:
            raise ValueError(f"Unknown student_id: {student_id}")

    # 1. Read manual label files first to know which manual arxiv_ids need Drive lookup
    manual_ids_raw: set[str] = set()
    for mf in manual_files:
        if mf.suffix.lower() in {".xlsx", ".xls"}:
            df_tmp = pd.read_excel(mf, sheet_name=0, dtype=str)
        else:
            df_tmp = pd.read_csv(mf, dtype=str, encoding="utf-8-sig")
        if "arxiv_id" in df_tmp.columns:
            manual_ids_raw.update(
                to_arxiv_id(str(v).strip()) for v in df_tmp["arxiv_id"].dropna().tolist() if str(v).strip()
            )

    # 2. Fast SSD scan of processed_dir to collect all paper IDs & BibTeX counts
    ssd_by_owner: Dict[str, List[tuple[str, Path]]] = {}
    proc_lookup: Dict[str, tuple[str, Path]] = {}
    if processed_dir.is_dir():
        for entry in sorted(processed_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            aid = to_arxiv_id(entry.name)
            owner = _owner_for_id(aid, members)
            if owner is None:
                continue
            ssd_by_owner.setdefault(owner, []).append((aid, entry))
            proc_lookup[aid] = (owner, entry)

    def _load_one(aid: str, owner: str, pdir: Path) -> PaperMatchingData:
        bibs = load_bibtex_entries(pdir)
        rdir = _find_paper_dir(raw_dir, aid)
        refs = load_references(rdir) if rdir is not None else []
        return PaperMatchingData(
            arxiv_id=aid,
            owner_student_id=owner,
            bib_entries=bibs,
            references=refs,
            citation_contexts={},
        )

    # 3. Load manual papers from Drive & validate manual labels
    papers_by_id: Dict[str, PaperMatchingData] = {}
    for aid in sorted(manual_ids_raw):
        if aid in proc_lookup:
            owner, pdir = proc_lookup[aid]
            papers_by_id[aid] = _load_one(aid, owner, pdir)

    manual_df = load_manual_labels(
        manual_paths=manual_files,
        papers_by_id=papers_by_id,
        strict_counts=strict_manual_counts,
    )
    manual_ids = set(manual_df["arxiv_id"].astype(str).unique())

    # 4. Select auto candidate pool per student: read Drive only for shuffled subset (with buffer)
    auto_candidate_papers: List[PaperMatchingData] = []
    for owner in sorted(ssd_by_owner):
        remaining = [(aid, pdir) for aid, pdir in ssd_by_owner[owner] if aid not in manual_ids]
        total_rem = len(remaining)
        target_count = max(
            min(min_auto_papers_per_student, total_rem),
            math.ceil(total_rem * auto_ratio),
        )
        # Read a deterministic shuffled slice with a 25% buffer for papers with no BibTeX / ambiguity
        seed_owner = random_state + int(owner) if owner.isdigit() else random_state
        rng = random.Random(seed_owner)
        shuffled = list(remaining)
        rng.shuffle(shuffled)
        buffer_limit = min(total_rem, max(target_count + 100, int(target_count * 1.25)))

        loaded_for_owner = 0
        for aid, pdir in shuffled:
            if loaded_for_owner >= buffer_limit:
                break
            bibs = load_bibtex_entries(pdir)
            if not bibs:
                continue
            rdir = _find_paper_dir(raw_dir, aid)
            refs = load_references(rdir) if rdir is not None else []
            auto_candidate_papers.append(
                PaperMatchingData(
                    arxiv_id=aid,
                    owner_student_id=owner,
                    bib_entries=bibs,
                    references=refs,
                    citation_contexts={},
                )
            )
            loaded_for_owner += 1
            if loaded_for_owner % 100 == 0:
                print(
                    f"[LABEL] Student {owner}: loaded {loaded_for_owner}/{buffer_limit} "
                    f"candidate papers from Drive (target auto={target_count})...",
                    flush=True,
                )

    auto_df, auto_audit = generate_auto_labels(
        papers=auto_candidate_papers,
        manual_arxiv_ids=manual_ids,
        auto_ratio=auto_ratio,
        min_auto_papers_per_student=min_auto_papers_per_student,
        title_sim_threshold=title_sim_threshold,
        random_state=random_state,
    )
    # Record true full remaining denominator per student in audit
    for owner, rem_list in ssd_by_owner.items():
        if owner in auto_audit.get("by_student", {}):
            auto_audit["by_student"][owner]["total_corpus_remaining_non_manual"] = len(
                [1 for aid, _ in rem_list if aid not in manual_ids]
            )

    combined = pd.concat([manual_df, auto_df], ignore_index=True)
    split_df, split_manifest = build_publication_splits(combined, random_state=random_state)

    labels_path = output_dir / "entry_labels.parquet"
    tmp_labels = labels_path.with_suffix(".parquet.tmp")
    split_df.to_parquet(tmp_labels, index=False)
    tmp_labels.replace(labels_path)

    atomic_json(output_dir / "split_manifest.json", split_manifest)
    atomic_json(output_dir / "auto_labeling_audit.json", auto_audit)

    return {
        "labels_path": str(labels_path),
        "split_manifest_path": str(output_dir / "split_manifest.json"),
        "split_manifest": split_manifest,
        "auto_audit": auto_audit,
        "total_entries": len(split_df),
        "manual_entries": len(manual_df),
        "auto_entries": len(auto_df),
    }


def run_training_stage(
    raw_dir: Path,
    processed_dir: Path,
    labels_path: Path,
    output_dir: Path,
    config_path: Optional[Path] = None,
    members_config: Path = Path("configs/members.csv"),
    student_id: Optional[str] = None,
    work_dir: Optional[Path] = None,
    generate_plots: bool = True,
) -> Dict[str, Any]:
    """Extract features (fit on train), train & compare 5 models, evaluate MRR@5, and export predictions."""
    cfg = load_model_config(config_path)
    seed = int(cfg["random_state"])
    fcfg = cfg["features"]
    mparams = cfg["models"]

    output_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = work_dir or output_dir
    scratch_dir.mkdir(parents=True, exist_ok=True)

    if not labels_path.is_file():
        raise FileNotFoundError(f"entry_labels.parquet not found: {labels_path}")
    entry_labels_df = pd.read_parquet(labels_path)
    if student_id is not None:
        entry_labels_df = entry_labels_df[
            entry_labels_df["owner_student_id"].astype(str) == str(student_id)
        ].copy()

    labeled_aids = set(entry_labels_df["arxiv_id"].astype(str).unique())
    papers = list(
        iter_matching_papers(
            raw_dir=raw_dir,
            processed_dir=processed_dir,
            members_config=members_config,
            student_id=student_id,
            allowed_arxiv_ids=labeled_aids,
        )
    )
    papers_by_id: Dict[str, PaperMatchingData] = {p.arxiv_id: p for p in papers}

    # Fit TF-IDF extractor strictly on TRAIN publications
    train_aids = set(
        entry_labels_df[entry_labels_df["partition"] == "train"]["arxiv_id"].astype(str).unique()
    )
    train_papers = [papers_by_id[aid] for aid in sorted(train_aids) if aid in papers_by_id]

    extractor = PairFeatureExtractor(
        max_word_features=int(fcfg["max_word_features"]),
        max_char_features=int(fcfg["max_char_features"]),
    ).fit(train_papers)

    # Stream features per split to local SSD Parquet
    feat_paths: Dict[str, Path] = {}
    pair_counts: Dict[str, int] = {}
    for part in ("train", "valid", "test"):
        p_out = scratch_dir / f"features_{part}.parquet"
        pair_counts[part] = extractor.transform_split_to_parquet(
            papers=papers,
            entry_labels_df=entry_labels_df,
            partition=part,
            output_path=p_out,
        )
        feat_paths[part] = p_out

    train_df = pd.read_parquet(feat_paths["train"])
    valid_df = pd.read_parquet(feat_paths["valid"])
    test_df = pd.read_parquet(feat_paths["test"])

    # Train and compare all 5 models; select best strictly by Validation MRR@5
    candidates = build_candidate_models(random_state=seed, model_params=mparams)
    comparison_rows: List[Dict[str, Any]] = []
    trained_bundles = {}
    best_model_name = ""
    best_valid_mrr = -1.0

    for name, est in candidates.items():
        bundle = fit_model(name, est, train_df, feature_columns=ALL_FEATURE_COLUMNS)
        trained_bundles[name] = bundle

        val_scores = score_pairs(bundle, valid_df)
        val_preds = rank_top5_predictions(valid_df, val_scores, entry_labels_df, partition="valid")
        val_m = compute_mrr_at_k(val_preds)

        test_scores = score_pairs(bundle, test_df)
        test_preds = rank_top5_predictions(test_df, test_scores, entry_labels_df, partition="test")
        test_m = compute_mrr_at_k(test_preds)

        comparison_rows.append(
            {
                "model_name": name,
                "valid_mrr_at_5": val_m["mrr_at_5"],
                "valid_recall_at_1": val_m["recall_at_1"],
                "valid_recall_at_5": val_m["recall_at_5"],
                "test_mrr_at_5": test_m["mrr_at_5"],
                "test_recall_at_1": test_m["recall_at_1"],
                "test_recall_at_5": test_m["recall_at_5"],
            }
        )
        if val_m["mrr_at_5"] > best_valid_mrr:
            best_valid_mrr = val_m["mrr_at_5"]
            best_model_name = name

    best_bundle = trained_bundles[best_model_name]

    # Generate final predictions across train, valid, test using the locked best model
    all_part_preds: List[pd.DataFrame] = []
    part_dfs = {"train": train_df, "valid": valid_df, "test": test_df}
    valid_preds_best = pd.DataFrame()
    test_preds_best = pd.DataFrame()
    for part in ("train", "valid", "test"):
        df_p = part_dfs[part]
        sc = score_pairs(best_bundle, df_p)
        preds_p = rank_top5_predictions(df_p, sc, entry_labels_df, partition=part)
        all_part_preds.append(preds_p)
        if part == "valid":
            valid_preds_best = preds_p
        elif part == "test":
            test_preds_best = preds_p

    full_preds_df = pd.concat(all_part_preds, ignore_index=True)

    # Detailed Valid/Test breakdowns, Feature Ablation, Error Analysis
    valid_metrics = evaluate_predictions_breakdown(
        valid_preds_best, entry_labels_df, random_state=seed
    )
    test_metrics = evaluate_predictions_breakdown(
        test_preds_best, entry_labels_df, random_state=seed
    )
    ablation_results = run_feature_ablation(
        train_df=train_df,
        valid_df=valid_df,
        test_df=test_df,
        entry_labels_df=entry_labels_df,
        model_name=best_model_name,
        random_state=seed,
        model_params=mparams,
    )
    error_df = analyze_errors(test_preds_best, papers_by_id, max_errors=50)

    # Save model & extractor artifacts
    joblib.dump(best_bundle, output_dir / "best_model.joblib")
    joblib.dump(extractor, output_dir / "feature_extractor.joblib")

    # Export pooled predictions.parquet + per-student predictions_<student_id>.parquet
    preds_path = output_dir / "predictions.parquet"
    num_pred_rows = write_predictions_parquet(full_preds_df, preds_path)

    owner_map = (
        entry_labels_df[["arxiv_id", "owner_student_id"]]
        .drop_duplicates()
        .set_index("arxiv_id")["owner_student_id"]
        .to_dict()
    )
    full_with_owner = full_preds_df.copy()
    full_with_owner["_owner"] = full_with_owner["arxiv_id"].map(owner_map)
    student_preds_paths: Dict[str, str] = {}
    for owner, grp in full_with_owner.groupby("_owner", sort=True):
        sp = output_dir / f"predictions_{owner}.parquet"
        write_predictions_parquet(grp.drop(columns=["_owner"]), sp)
        student_preds_paths[str(owner)] = str(sp)

    pd.DataFrame(comparison_rows).to_csv(output_dir / "model_comparison.csv", index=False)
    pd.DataFrame(ablation_results).to_csv(output_dir / "feature_ablation.csv", index=False)
    error_df.to_csv(output_dir / "error_analysis.csv", index=False, encoding="utf-8-sig")

    plots: Dict[str, str] = {}
    if generate_plots:
        plots = generate_poster_plots(
            model_comparison=comparison_rows,
            ablation_results=ablation_results,
            train_features_df=train_df,
            output_dir=output_dir,
        )

    report = {
        "random_state": seed,
        "best_model": best_model_name,
        "best_valid_mrr_at_5": best_valid_mrr,
        "pair_counts": pair_counts,
        "feature_paths": {k: str(v) for k, v in feat_paths.items()},
        "predictions_rows": num_pred_rows,
        "predictions_parquet": str(preds_path),
        "student_predictions_parquet": student_preds_paths,
        "model_comparison": comparison_rows,
        "valid_metrics": valid_metrics,
        "test_metrics": test_metrics,
        "feature_ablation": ablation_results,
        "error_count": len(error_df),
        "plots": plots,
    }
    atomic_json(output_dir / "evaluation_report.json", report)
    return report


# Backwards-compatible aliases
run_export_manual_step = run_export_manual_stage
run_labeling_pipeline = run_labeling_stage
run_training_pipeline = run_training_stage
