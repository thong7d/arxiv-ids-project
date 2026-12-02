"""Traditional CPU Machine Learning models and deterministic Top-5 ranking for Milestone 3."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .features import ALL_FEATURE_COLUMNS


class HeuristicExactMatcher:
    """Rule-based deterministic baseline matcher (no training required)."""

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "HeuristicExactMatcher":
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        doi = X["doi_exact"].to_numpy(dtype=np.float64) if "doi_exact" in X else 0.0
        aid = X["arxiv_id_exact"].to_numpy(dtype=np.float64) if "arxiv_id_exact" in X else 0.0
        tex = X["title_exact_match"].to_numpy(dtype=np.float64) if "title_exact_match" in X else 0.0
        tlev = X["title_levenshtein"].to_numpy(dtype=np.float64) if "title_levenshtein" in X else 0.0
        afirst = X["author_first_exact"].to_numpy(dtype=np.float64) if "author_first_exact" in X else 0.0
        yle1 = X["year_diff_le_1"].to_numpy(dtype=np.float64) if "year_diff_le_1" in X else 0.0

        score = np.zeros(len(X), dtype=np.float64)
        score = np.maximum(score, tlev * 0.80)
        high_rule = ((tlev >= 0.95) & (afirst > 0.5) & (yle1 > 0.5)).astype(np.float64)
        score = np.maximum(score, high_rule * 0.95)
        score = np.maximum(score, tex * 0.98)
        score = np.maximum(score, aid * 0.995)
        score = np.maximum(score, doi * 1.0)
        score = np.clip(score, 0.0, 1.0)
        return np.column_stack([1.0 - score, score])


class WeightedSimilarityMatcher:
    """Transparent hand-crafted weighted linear similarity baseline."""

    WEIGHTS: Dict[str, float] = {
        "doi_exact": 0.35,
        "arxiv_id_exact": 0.35,
        "title_exact_match": 0.20,
        "title_levenshtein": 0.22,
        "title_jaro_winkler": 0.12,
        "title_token_jaccard": 0.14,
        "title_word_tfidf_cos": 0.16,
        "title_char_tfidf_cos": 0.12,
        "author_first_exact": 0.10,
        "author_surname_jaccard": 0.08,
        "year_exact": 0.05,
        "year_diff_le_1": 0.04,
    }

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "WeightedSimilarityMatcher":
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        raw = np.zeros(len(X), dtype=np.float64)
        total_w = 0.0
        for col, w in self.WEIGHTS.items():
            if col in X.columns:
                raw += w * X[col].to_numpy(dtype=np.float64)
                total_w += w
        if total_w > 0:
            score = np.clip(raw / total_w, 0.0, 1.0)
        else:
            score = np.zeros(len(X), dtype=np.float64)
        return np.column_stack([1.0 - score, score])


@dataclass
class TrainedModelBundle:
    name: str
    feature_columns: List[str]
    estimator: Any


def build_candidate_models(
    random_state: int = 42,
    model_params: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Instantiate the 5 traditional CPU models required by Milestone 3."""
    params = model_params or {}
    lr_cfg = params.get("logistic_regression", {})
    rf_cfg = params.get("random_forest", {})
    hgb_cfg = params.get("hist_gradient_boosting", {})

    return {
        "heuristic_exact": HeuristicExactMatcher(),
        "weighted_similarity": WeightedSimilarityMatcher(),
        "logistic_regression": Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        C=float(lr_cfg.get("C", 1.0)),
                        class_weight="balanced",
                        max_iter=int(lr_cfg.get("max_iter", 1000)),
                        random_state=random_state,
                    ),
                ),
            ]
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=int(rf_cfg.get("n_estimators", 200)),
            max_depth=int(rf_cfg.get("max_depth", 14)),
            min_samples_leaf=int(rf_cfg.get("min_samples_leaf", 5)),
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=random_state,
        ),
        "hist_gradient_boosting": HistGradientBoostingClassifier(
            max_iter=int(hgb_cfg.get("max_iter", 200)),
            max_depth=int(hgb_cfg.get("max_depth", 8)),
            learning_rate=float(hgb_cfg.get("learning_rate", 0.05)),
            l2_regularization=float(hgb_cfg.get("l2_regularization", 1.0)),
            random_state=random_state,
        ),
    }


def _compute_balanced_sample_weights(y: np.ndarray) -> np.ndarray:
    pos = max(1, int(np.sum(y == 1)))
    neg = max(1, int(np.sum(y == 0)))
    total = pos + neg
    w_pos = total / (2.0 * pos)
    w_neg = total / (2.0 * neg)
    return np.where(y == 1, w_pos, w_neg).astype(np.float64)


def fit_model(
    name: str,
    estimator: Any,
    train_df: pd.DataFrame,
    feature_columns: Optional[Sequence[str]] = None,
) -> TrainedModelBundle:
    """Fit a single candidate model on the training pair feature DataFrame."""
    cols = list(feature_columns or ALL_FEATURE_COLUMNS)
    X = train_df[cols].fillna(0.0)
    y = train_df["label"].to_numpy(dtype=np.int32)

    if isinstance(estimator, (HeuristicExactMatcher, WeightedSimilarityMatcher)):
        estimator.fit(X, y)
    elif len(np.unique(y)) < 2:
        # Degenerate tiny fixture guard: fallback to weighted similarity
        fallback = WeightedSimilarityMatcher().fit(X, y)
        return TrainedModelBundle(name=name, feature_columns=cols, estimator=fallback)
    elif isinstance(estimator, HistGradientBoostingClassifier):
        sw = _compute_balanced_sample_weights(y)
        estimator.fit(X, y, sample_weight=sw)
    else:
        estimator.fit(X, y)

    return TrainedModelBundle(name=name, feature_columns=cols, estimator=estimator)


def score_pairs(bundle: TrainedModelBundle, pairs_df: pd.DataFrame) -> np.ndarray:
    """Return positive-class match probabilities for each row in pairs_df."""
    if pairs_df.empty:
        return np.array([], dtype=np.float64)
    X = pairs_df[bundle.feature_columns].fillna(0.0)
    proba = bundle.estimator.predict_proba(X)
    if proba.ndim == 2 and proba.shape[1] >= 2:
        return proba[:, 1].astype(np.float64)
    return proba.ravel().astype(np.float64)


def rank_top5_predictions(
    pairs_df: pd.DataFrame,
    scores: np.ndarray,
    entry_labels_df: pd.DataFrame,
    partition: Optional[str] = None,
) -> pd.DataFrame:
    """Rank all n candidates per (arxiv_id, citation_key) and emit deterministic Top-5 rows.

    Tie-breaking is strictly deterministic on canonical ref_arxiv_id (ascending).
    If n < 5 (or n == 0), remaining cand_k slots are None.
    """
    target_entries = (
        entry_labels_df[entry_labels_df["partition"] == partition]
        if partition is not None
        else entry_labels_df
    )

    ranked_map: Dict[tuple[str, str], List[str]] = {}
    if not pairs_df.empty and len(scores) == len(pairs_df):
        work = pairs_df[["arxiv_id", "citation_key", "ref_arxiv_id"]].copy()
        work["_score"] = scores
        # Sort descending by score, ascending by ref_arxiv_id for deterministic tie-break
        work = work.sort_values(
            by=["arxiv_id", "citation_key", "_score", "ref_arxiv_id"],
            ascending=[True, True, False, True],
            kind="mergesort",
        )
        for (aid, ckey), grp in work.groupby(["arxiv_id", "citation_key"], sort=False):
            ranked_map[(str(aid), str(ckey))] = grp["ref_arxiv_id"].astype(str).tolist()[:5]

    rows: List[Dict[str, Any]] = []
    for _, erow in target_entries.iterrows():
        aid = str(erow["arxiv_id"])
        ckey = str(erow["citation_key"])
        part = str(erow["partition"])
        gt = None if pd.isna(erow["groundtruth_arxiv_id"]) else str(erow["groundtruth_arxiv_id"])
        cands = ranked_map.get((aid, ckey), [])
        rows.append(
            {
                "arxiv_id": aid,
                "partition": part,
                "citation_key": ckey,
                "groundtruth_arxiv_id": gt,
                "cand_1": cands[0] if len(cands) > 0 else None,
                "cand_2": cands[1] if len(cands) > 1 else None,
                "cand_3": cands[2] if len(cands) > 2 else None,
                "cand_4": cands[3] if len(cands) > 3 else None,
                "cand_5": cands[4] if len(cands) > 4 else None,
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "arxiv_id",
            "partition",
            "citation_key",
            "groundtruth_arxiv_id",
            "cand_1",
            "cand_2",
            "cand_3",
            "cand_4",
            "cand_5",
        ],
    )
