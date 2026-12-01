"""MRR@5 evaluation, bootstrap CIs, feature ablation, error analysis, and poster plots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .data_loader import PaperMatchingData
from .features import ALL_FEATURE_COLUMNS, FEATURE_GROUPS
from .models import build_candidate_models, fit_model, rank_top5_predictions, score_pairs


def reciprocal_ranks(predictions_df: pd.DataFrame, k: int = 5) -> np.ndarray:
    """Compute per-query reciprocal rank at k.

    Per SPEC_AUDIT_2026-11-13.md:
    - All labeled entries are included in the denominator |Q|.
    - If groundtruth_arxiv_id is null or not found in cand_1..cand_k, score is 0.0.
    """
    if predictions_df.empty:
        return np.array([], dtype=np.float64)

    cand_cols = [f"cand_{i}" for i in range(1, k + 1)]
    rr = np.zeros(len(predictions_df), dtype=np.float64)
    gt_series = predictions_df["groundtruth_arxiv_id"].tolist()
    cands_matrix = predictions_df[cand_cols].values.tolist()

    for idx, (gt, cands) in enumerate(zip(gt_series, cands_matrix)):
        if gt is None or (isinstance(gt, float) and np.isnan(gt)):
            rr[idx] = 0.0
            continue
        gt_str = str(gt).strip()
        if not gt_str:
            rr[idx] = 0.0
            continue
        for rank_idx, cand in enumerate(cands, start=1):
            if cand is not None and not (isinstance(cand, float) and np.isnan(cand)):
                if str(cand).strip() == gt_str:
                    rr[idx] = 1.0 / rank_idx
                    break
    return rr


def compute_mrr_at_k(predictions_df: pd.DataFrame, k: int = 5) -> Dict[str, Any]:
    """Compute official MRR@5 along with Recall@1, Recall@5, and coverage metrics."""
    total = len(predictions_df)
    if total == 0:
        return {
            "mrr_at_5": 0.0,
            "recall_at_1": 0.0,
            "recall_at_5": 0.0,
            "total_queries": 0,
            "positive_groundtruth_queries": 0,
            "null_groundtruth_queries": 0,
            "positive_coverage": 0.0,
            "mrr_at_5_on_positives": 0.0,
        }

    rr = reciprocal_ranks(predictions_df, k=k)
    has_gt = predictions_df["groundtruth_arxiv_id"].notna() & (
        predictions_df["groundtruth_arxiv_id"].astype(str).str.strip() != ""
    )
    pos_count = int(has_gt.sum())
    null_count = total - pos_count
    pos_rr = rr[has_gt.to_numpy()]

    return {
        "mrr_at_5": float(np.mean(rr)),
        "recall_at_1": float(np.mean(rr == 1.0)),
        "recall_at_5": float(np.mean(rr > 0.0)),
        "total_queries": total,
        "positive_groundtruth_queries": pos_count,
        "null_groundtruth_queries": null_count,
        "positive_coverage": float(pos_count / total),
        "mrr_at_5_on_positives": float(np.mean(pos_rr)) if pos_count > 0 else 0.0,
    }


def bootstrap_mrr_ci(
    predictions_df: pd.DataFrame,
    n_resamples: int = 1000,
    alpha: float = 0.05,
    random_state: int = 42,
) -> Tuple[float, float]:
    """Compute percentile bootstrap confidence interval for MRR@5 across queries."""
    rr = reciprocal_ranks(predictions_df, k=5)
    n = len(rr)
    if n == 0:
        return 0.0, 0.0
    rng = np.random.default_rng(random_state)
    indices = rng.integers(0, n, size=(n_resamples, n))
    means = rr[indices].mean(axis=1)
    low = float(np.percentile(means, 100.0 * (alpha / 2.0)))
    high = float(np.percentile(means, 100.0 * (1.0 - alpha / 2.0)))
    return low, high


def evaluate_predictions_breakdown(
    predictions_df: pd.DataFrame,
    entry_labels_df: pd.DataFrame,
    random_state: int = 42,
) -> Dict[str, Any]:
    """Report pooled, manual, auto, and per-student MRR@5 with 95% bootstrap CI."""
    meta = entry_labels_df[["arxiv_id", "citation_key", "owner_student_id", "label_source"]].drop_duplicates()
    merged = predictions_df.merge(meta, on=["arxiv_id", "citation_key"], how="left")

    pooled = compute_mrr_at_k(merged)
    ci_lo, ci_hi = bootstrap_mrr_ci(merged, random_state=random_state)
    pooled["ci95_low"] = ci_lo
    pooled["ci95_high"] = ci_hi

    by_source: Dict[str, Any] = {}
    for src in ("manual", "auto"):
        sub = merged[merged["label_source"] == src]
        m = compute_mrr_at_k(sub)
        lo, hi = bootstrap_mrr_ci(sub, random_state=random_state)
        m["ci95_low"] = lo
        m["ci95_high"] = hi
        by_source[src] = m

    by_student: Dict[str, Any] = {}
    for owner, grp in merged.groupby("owner_student_id", sort=True):
        m = compute_mrr_at_k(grp)
        lo, hi = bootstrap_mrr_ci(grp, random_state=random_state)
        m["ci95_low"] = lo
        m["ci95_high"] = hi
        by_student[str(owner)] = m

    return {
        "pooled": pooled,
        "by_source": by_source,
        "by_student": by_student,
    }


def run_feature_ablation(
    train_df: pd.DataFrame,
    valid_df: pd.DataFrame,
    test_df: pd.DataFrame,
    entry_labels_df: pd.DataFrame,
    model_name: str,
    random_state: int = 42,
    model_params: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Run 4-configuration feature ablation study required by PLAN.md Phase 6."""
    ablation_specs = [
        ("title_only", FEATURE_GROUPS["title"]),
        (
            "title_author_year",
            FEATURE_GROUPS["title"] + FEATURE_GROUPS["author"] + FEATURE_GROUPS["temporal"],
        ),
        (
            "all_without_hierarchy",
            FEATURE_GROUPS["title"]
            + FEATURE_GROUPS["author"]
            + FEATURE_GROUPS["temporal"]
            + FEATURE_GROUPS["identifier"],
        ),
        ("all_features", ALL_FEATURE_COLUMNS),
    ]

    results: List[Dict[str, Any]] = []
    for abl_name, cols in ablation_specs:
        candidates = build_candidate_models(random_state=random_state, model_params=model_params)
        estimator = candidates[model_name]
        bundle = fit_model(model_name, estimator, train_df, feature_columns=cols)

        val_scores = score_pairs(bundle, valid_df)
        val_preds = rank_top5_predictions(valid_df, val_scores, entry_labels_df, partition="valid")
        val_metrics = compute_mrr_at_k(val_preds)

        test_scores = score_pairs(bundle, test_df)
        test_preds = rank_top5_predictions(test_df, test_scores, entry_labels_df, partition="test")
        test_metrics = compute_mrr_at_k(test_preds)

        results.append(
            {
                "ablation": abl_name,
                "num_features": len(cols),
                "model_name": model_name,
                "valid_mrr_at_5": val_metrics["mrr_at_5"],
                "test_mrr_at_5": test_metrics["mrr_at_5"],
                "test_recall_at_1": test_metrics["recall_at_1"],
                "test_recall_at_5": test_metrics["recall_at_5"],
            }
        )
    return results


def analyze_errors(
    test_preds_df: pd.DataFrame,
    papers_by_id: Dict[str, PaperMatchingData],
    max_errors: int = 50,
) -> pd.DataFrame:
    """Produce structured error analysis table (>= 20 errors when available)."""
    rr = reciprocal_ranks(test_preds_df, k=5)
    error_rows: List[Dict[str, Any]] = []

    for idx, (_, row) in enumerate(test_preds_df.iterrows()):
        score = float(rr[idx])
        if score == 1.0:
            continue
        aid = str(row["arxiv_id"])
        ckey = str(row["citation_key"])
        gt = None if pd.isna(row["groundtruth_arxiv_id"]) else str(row["groundtruth_arxiv_id"])
        cand1 = None if pd.isna(row["cand_1"]) else str(row["cand_1"])

        paper = papers_by_id.get(aid)
        bib = paper.bib_map().get(ckey) if paper is not None else None
        rmap = paper.ref_map() if paper is not None else {}
        gt_ref = rmap.get(gt) if gt else None
        c1_ref = rmap.get(cand1) if cand1 else None

        if gt is None:
            category = "no_arxiv_groundtruth"
        elif bib is not None and not bib.title.strip():
            category = "missing_bib_title"
        elif score > 0.0:
            category = "ranked_in_top5_not_top1"
        elif not rmap:
            category = "no_s2_candidates"
        else:
            category = "missed_outside_top5"

        error_rows.append(
            {
                "arxiv_id": aid,
                "citation_key": ckey,
                "groundtruth_arxiv_id": gt or "",
                "cand_1": cand1 or "",
                "reciprocal_rank": round(score, 4),
                "error_category": category,
                "bib_title": bib.title if bib else "",
                "bib_year": bib.year if (bib and bib.year is not None) else "",
                "gt_title": gt_ref.title if gt_ref else "",
                "cand_1_title": c1_ref.title if c1_ref else "",
            }
        )
        if len(error_rows) >= max_errors:
            break

    return pd.DataFrame(error_rows)


def generate_poster_plots(
    model_comparison: List[Dict[str, Any]],
    ablation_results: List[Dict[str, Any]],
    train_features_df: pd.DataFrame,
    output_dir: Path,
) -> Dict[str, str]:
    """Generate high-DPI PNG figures for the A2 Portrait Poster."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plots_dir = output_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    saved: Dict[str, str] = {}

    # 1. Model comparison chart (Valid vs Test MRR@5)
    if model_comparison:
        df_m = pd.DataFrame(model_comparison)
        fig, ax = plt.subplots(figsize=(8, 4.5), dpi=300)
        x = np.arange(len(df_m))
        width = 0.36
        ax.bar(x - width / 2, df_m["valid_mrr_at_5"], width, label="Validation MRR@5", color="#2563eb")
        ax.bar(x + width / 2, df_m["test_mrr_at_5"], width, label="Test MRR@5", color="#16a34a")
        ax.set_xticks(x)
        ax.set_xticklabels(df_m["model_name"], rotation=20, ha="right")
        ax.set_ylim(0, 1.05)
        ax.set_ylabel("MRR@5")
        ax.set_title("Model Comparison — Validation vs Test MRR@5")
        ax.legend()
        ax.grid(axis="y", linestyle="--", alpha=0.4)
        fig.tight_layout()
        p1 = plots_dir / "model_comparison_mrr.png"
        fig.savefig(p1)
        plt.close(fig)
        saved["model_comparison"] = str(p1)

    # 2. Feature ablation chart
    if ablation_results:
        df_a = pd.DataFrame(ablation_results)
        fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=300)
        x = np.arange(len(df_a))
        ax.bar(x, df_a["test_mrr_at_5"], color="#7c3aed", width=0.55)
        ax.set_xticks(x)
        ax.set_xticklabels(df_a["ablation"], rotation=15, ha="right")
        ax.set_ylim(0, 1.05)
        ax.set_ylabel("Test MRR@5")
        ax.set_title("Feature Ablation Study (Test MRR@5)")
        for idx, val in enumerate(df_a["test_mrr_at_5"]):
            ax.text(idx, val + 0.02, f"{val:.3f}", ha="center", fontsize=9)
        ax.grid(axis="y", linestyle="--", alpha=0.4)
        fig.tight_layout()
        p2 = plots_dir / "feature_ablation_mrr.png"
        fig.savefig(p2)
        plt.close(fig)
        saved["feature_ablation"] = str(p2)

    # 3. Key feature distributions (Positive vs Negative)
    if not train_features_df.empty and "label" in train_features_df.columns:
        key_feats = [
            "title_levenshtein",
            "title_word_tfidf_cos",
            "author_surname_jaccard",
            "hier_min_norm_pos",
        ]
        avail = [c for c in key_feats if c in train_features_df.columns]
        if avail:
            fig, axes = plt.subplots(2, 2, figsize=(9, 6), dpi=300)
            pos = train_features_df[train_features_df["label"] == 1]
            neg = train_features_df[train_features_df["label"] == 0]
            if len(neg) > 50000:
                neg = neg.sample(50000, random_state=42)
            for ax, col in zip(axes.ravel(), avail):
                ax.hist(neg[col].dropna(), bins=25, alpha=0.55, density=True, label="Negative (0)", color="#ef4444")
                if not pos.empty:
                    ax.hist(pos[col].dropna(), bins=25, alpha=0.65, density=True, label="Positive (1)", color="#10b981")
                ax.set_title(col)
                ax.legend(fontsize=8)
                ax.grid(alpha=0.3)
            fig.suptitle("Positive vs Negative Feature Distributions (Train Set)")
            fig.tight_layout()
            p3 = plots_dir / "feature_distributions.png"
            fig.savefig(p3)
            plt.close(fig)
            saved["feature_distributions"] = str(p3)

    return saved
