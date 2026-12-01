"""Feature engineering for Milestone 3 reference matching (5 groups + missing flags)."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from rapidfuzz import fuzz
from rapidfuzz.distance import JaroWinkler, Levenshtein
from sklearn.feature_extraction.text import TfidfVectorizer

from .cleaning import (
    clean_title,
    clean_title_no_stopwords,
    extract_surnames,
    normalize_doi,
    tokenize_title,
)
from .data_loader import CitationContext, PaperMatchingData

FEATURE_GROUPS: Dict[str, List[str]] = {
    "title": [
        "title_levenshtein",
        "title_jaro_winkler",
        "title_token_jaccard",
        "title_token_set_ratio",
        "title_word_tfidf_cos",
        "title_char_tfidf_cos",
        "title_len_ratio",
        "title_exact_match",
        "title_missing_flag",
    ],
    "author": [
        "author_first_exact",
        "author_first_sim",
        "author_surname_jaccard",
        "author_overlap_ratio",
        "author_count_diff",
        "author_missing_flag",
    ],
    "temporal": [
        "year_exact",
        "year_abs_diff",
        "year_diff_le_1",
        "year_signed_diff",
        "year_missing_flag",
    ],
    "identifier": [
        "doi_exact",
        "arxiv_id_exact",
        "has_identifier_flag",
    ],
    "hierarchy": [
        "hier_frequency",
        "hier_first_depth",
        "hier_min_norm_pos",
        "hier_in_intro",
        "hier_in_related",
        "hier_in_method",
        "hier_in_exp",
        "hier_missing_flag",
    ],
}

ALL_FEATURE_COLUMNS: List[str] = [
    col for group_cols in FEATURE_GROUPS.values() for col in group_cols
]

_INTRO_RE = re.compile(r"\b(intro|introduction|overview|motivation|background)\b", re.I)
_RELATED_RE = re.compile(r"\b(related|prior|previous|literature|survey)\b", re.I)
_METHOD_RE = re.compile(
    r"\b(method|methodology|approach|model|architecture|framework|algorithm|preliminar|setup)\b",
    re.I,
)
_EXP_RE = re.compile(
    r"\b(experiment|evaluation|result|dataset|benchmark|ablation|empirical|analysis)\b",
    re.I,
)


def _section_flags(section_titles: Sequence[str]) -> tuple[float, float, float, float]:
    joined = " ".join(section_titles or [])
    if not joined:
        return 0.0, 0.0, 0.0, 0.0
    return (
        1.0 if _INTRO_RE.search(joined) else 0.0,
        1.0 if _RELATED_RE.search(joined) else 0.0,
        1.0 if _METHOD_RE.search(joined) else 0.0,
        1.0 if _EXP_RE.search(joined) else 0.0,
    )


class PairFeatureExtractor:
    """Leakage-free feature extractor: TF-IDF vectorizers fit ONLY on training publications."""

    def __init__(
        self,
        max_word_features: int = 20000,
        max_char_features: int = 30000,
    ) -> None:
        self.max_word_features = max_word_features
        self.max_char_features = max_char_features
        self.word_vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            max_features=max_word_features,
            sublinear_tf=True,
            dtype=np.float32,
        )
        self.char_vectorizer = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 4),
            max_features=max_char_features,
            sublinear_tf=True,
            dtype=np.float32,
        )
        self._fitted = False

    def fit(self, train_papers: Sequence[PaperMatchingData]) -> "PairFeatureExtractor":
        """Fit word and character TF-IDF vectorizers strictly on training publication titles."""
        corpus_word: List[str] = []
        corpus_char: List[str] = []
        for paper in train_papers:
            for bib in paper.bib_entries:
                w = clean_title_no_stopwords(bib.title)
                c = clean_title(bib.title)
                if w:
                    corpus_word.append(w)
                if c:
                    corpus_char.append(c)
            for ref in paper.references:
                w = clean_title_no_stopwords(ref.title)
                c = clean_title(ref.title)
                if w:
                    corpus_word.append(w)
                if c:
                    corpus_char.append(c)

        if not corpus_word:
            corpus_word = ["placeholder"]
        if not corpus_char:
            corpus_char = ["placeholder"]

        self.word_vectorizer.fit(corpus_word)
        self.char_vectorizer.fit(corpus_char)
        self._fitted = True
        return self

    def transform_paper(
        self,
        paper: PaperMatchingData,
        groundtruth_by_key: Optional[Dict[str, Optional[str]]] = None,
        partition: Optional[str] = None,
    ) -> pd.DataFrame:
        """Compute full m x n feature matrix for a single publication."""
        if not self._fitted:
            raise RuntimeError("PairFeatureExtractor must be fitted on training papers first.")

        bibs = paper.bib_entries
        refs = paper.references
        if not bibs or not refs:
            base_cols = [
                "arxiv_id",
                "owner_student_id",
                "partition",
                "citation_key",
                "ref_arxiv_id",
                "label",
            ] + ALL_FEATURE_COLUMNS
            return pd.DataFrame(columns=base_cols)

        # Precompute cleaned titles, tokens, surnames, DOIs for bibs and refs
        b_clean = [clean_title(b.title) for b in bibs]
        b_word = [clean_title_no_stopwords(b.title) for b in bibs]
        b_tokens = [set(tokenize_title(b.title, drop_stopwords=True)) for b in bibs]
        b_surnames = [extract_surnames(b.authors) for b in bibs]
        b_surname_sets = [set(s) for s in b_surnames]
        b_dois = [normalize_doi(b.doi) for b in bibs]

        r_clean = [clean_title(r.title) for r in refs]
        r_word = [clean_title_no_stopwords(r.title) for r in refs]
        r_tokens = [set(tokenize_title(r.title, drop_stopwords=True)) for r in refs]
        r_surnames = [extract_surnames(r.authors) for r in refs]
        r_surname_sets = [set(s) for s in r_surnames]
        r_dois = [normalize_doi(r.doi) for r in refs]

        # Vectorized cosine similarities for the entire m x n matrix at once
        B_w = self.word_vectorizer.transform(b_word)
        R_w = self.word_vectorizer.transform(r_word)
        word_cos_mat = (B_w @ R_w.T).toarray()

        B_c = self.char_vectorizer.transform(b_clean)
        R_c = self.char_vectorizer.transform(r_clean)
        char_cos_mat = (B_c @ R_c.T).toarray()

        rows: List[Dict[str, Any]] = []
        for i, bib in enumerate(bibs):
            bt = b_clean[i]
            btoks = b_tokens[i]
            bsur = b_surnames[i]
            bset = b_surname_sets[i]
            bdoi = b_dois[i]
            b_has_id = 1.0 if (bdoi or bib.extracted_arxiv_id) else 0.0

            ctx: Optional[CitationContext] = paper.citation_contexts.get(bib.citation_key)
            if ctx is not None:
                h_freq = math.log1p(max(0, ctx.frequency))
                h_depth = float(ctx.first_depth)
                h_pos = float(min(1.0, max(0.0, ctx.min_normalized_position)))
                h_intro, h_rel, h_meth, h_exp = _section_flags(ctx.section_titles)
                h_miss = 0.0
            else:
                h_freq = 0.0
                h_depth = 0.0
                h_pos = 1.0
                h_intro = h_rel = h_meth = h_exp = 0.0
                h_miss = 1.0

            gt_id = groundtruth_by_key.get(bib.citation_key) if groundtruth_by_key is not None else None

            for j, ref in enumerate(refs):
                rt = r_clean[j]
                rtoks = r_tokens[j]
                rsur = r_surnames[j]
                rset = r_surname_sets[j]
                rdoi = r_dois[j]

                # 1. Title features
                if bt and rt:
                    t_lev = float(Levenshtein.normalized_similarity(bt, rt))
                    t_jw = float(JaroWinkler.normalized_similarity(bt, rt))
                    t_set = float(fuzz.token_set_ratio(bt, rt) / 100.0)
                    union_len = len(btoks | rtoks)
                    t_jac = float(len(btoks & rtoks) / union_len) if union_len else 0.0
                    t_len_ratio = float(min(len(bt), len(rt)) / max(len(bt), len(rt)))
                    t_exact = 1.0 if bt == rt else 0.0
                    t_miss = 0.0
                else:
                    t_lev = t_jw = t_set = t_jac = t_len_ratio = t_exact = 0.0
                    t_miss = 1.0

                t_wcos = float(word_cos_mat[i, j])
                t_ccos = float(char_cos_mat[i, j])

                # 2. Author features
                if bsur and rsur:
                    a_first_exact = 1.0 if bsur[0] == rsur[0] else 0.0
                    a_first_sim = float(JaroWinkler.normalized_similarity(bsur[0], rsur[0]))
                    a_inter = len(bset & rset)
                    a_union = len(bset | rset)
                    a_jac = float(a_inter / a_union) if a_union else 0.0
                    a_ov = float(a_inter / min(len(bset), len(rset))) if (bset and rset) else 0.0
                    a_cdiff = float(abs(len(bsur) - len(rsur)))
                    a_miss = 0.0
                else:
                    a_first_exact = a_first_sim = a_jac = a_ov = 0.0
                    a_cdiff = float(abs(len(bsur) - len(rsur)))
                    a_miss = 1.0

                # 3. Temporal features
                if bib.year is not None and ref.year is not None:
                    diff = bib.year - ref.year
                    abs_diff = abs(diff)
                    y_exact = 1.0 if abs_diff == 0 else 0.0
                    y_abs = float(min(50, abs_diff))
                    y_le1 = 1.0 if abs_diff <= 1 else 0.0
                    y_signed = float(max(-20, min(20, diff)))
                    y_miss = 0.0
                else:
                    y_exact = y_le1 = y_abs = y_signed = 0.0
                    y_miss = 1.0

                # 4. Identifier features
                id_doi = 1.0 if (bdoi and rdoi and bdoi == rdoi) else 0.0
                id_arxiv = (
                    1.0
                    if (bib.extracted_arxiv_id and bib.extracted_arxiv_id == ref.ref_arxiv_id)
                    else 0.0
                )

                label = 1 if (gt_id is not None and ref.ref_arxiv_id == gt_id) else 0

                rows.append(
                    {
                        "arxiv_id": paper.arxiv_id,
                        "owner_student_id": paper.owner_student_id,
                        "partition": partition or "",
                        "citation_key": bib.citation_key,
                        "ref_arxiv_id": ref.ref_arxiv_id,
                        "label": label,
                        "title_levenshtein": t_lev,
                        "title_jaro_winkler": t_jw,
                        "title_token_jaccard": t_jac,
                        "title_token_set_ratio": t_set,
                        "title_word_tfidf_cos": t_wcos,
                        "title_char_tfidf_cos": t_ccos,
                        "title_len_ratio": t_len_ratio,
                        "title_exact_match": t_exact,
                        "title_missing_flag": t_miss,
                        "author_first_exact": a_first_exact,
                        "author_first_sim": a_first_sim,
                        "author_surname_jaccard": a_jac,
                        "author_overlap_ratio": a_ov,
                        "author_count_diff": a_cdiff,
                        "author_missing_flag": a_miss,
                        "year_exact": y_exact,
                        "year_abs_diff": y_abs,
                        "year_diff_le_1": y_le1,
                        "year_signed_diff": y_signed,
                        "year_missing_flag": y_miss,
                        "doi_exact": id_doi,
                        "arxiv_id_exact": id_arxiv,
                        "has_identifier_flag": b_has_id,
                        "hier_frequency": h_freq,
                        "hier_first_depth": h_depth,
                        "hier_min_norm_pos": h_pos,
                        "hier_in_intro": h_intro,
                        "hier_in_related": h_rel,
                        "hier_in_method": h_meth,
                        "hier_in_exp": h_exp,
                        "hier_missing_flag": h_miss,
                    }
                )

        return pd.DataFrame(rows)

    def transform_split_to_parquet(
        self,
        papers: Sequence[PaperMatchingData],
        entry_labels_df: pd.DataFrame,
        partition: str,
        output_path: Path,
    ) -> int:
        """Stream feature extraction paper-by-paper to Parquet to keep Colab RAM bounded."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        part_labels = entry_labels_df[entry_labels_df["partition"] == partition]
        gt_lookup: Dict[str, Dict[str, Optional[str]]] = {}
        for aid, grp in part_labels.groupby("arxiv_id"):
            gt_lookup[str(aid)] = {
                str(r["citation_key"]): (
                    None if pd.isna(r["groundtruth_arxiv_id"]) else str(r["groundtruth_arxiv_id"])
                )
                for _, r in grp.iterrows()
            }

        writer: Optional[pq.ParquetWriter] = None
        total_rows = 0
        tmp_path = output_path.with_suffix(".parquet.tmp")
        try:
            for paper in papers:
                if paper.arxiv_id not in gt_lookup:
                    continue
                df_paper = self.transform_paper(
                    paper,
                    groundtruth_by_key=gt_lookup[paper.arxiv_id],
                    partition=partition,
                )
                if df_paper.empty:
                    continue
                table = pa.Table.from_pandas(df_paper, preserve_index=False)
                if writer is None:
                    writer = pq.ParquetWriter(tmp_path, table.schema, compression="zstd")
                writer.write_table(table)
                total_rows += len(df_paper)
            if writer is None:
                empty_df = self.transform_paper(
                    PaperMatchingData(arxiv_id="", owner_student_id=""),
                    partition=partition,
                )
                table = pa.Table.from_pandas(empty_df, preserve_index=False)
                pq.write_table(table, tmp_path, compression="zstd")
        finally:
            if writer is not None:
                writer.close()

        tmp_path.replace(output_path)
        return total_rows
