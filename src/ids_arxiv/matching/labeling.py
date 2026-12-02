"""Manual labeling export/import, high-precision auto-labeling, and leakage-free splits."""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from rapidfuzz import fuzz

from ..discovery import to_arxiv_id
from ..storage import atomic_json
from .cleaning import (
    clean_title,
    extract_surnames,
    normalize_doi,
)
from .data_loader import BibEntry, CandidateRef, PaperMatchingData

NULL_TOKENS = {"", "null", "none", "na", "n/a", "nan", "-"}


def _quick_pair_score(bib: BibEntry, ref: CandidateRef) -> Tuple[float, str]:
    """Fast deterministic score and rule tag for high-precision auto-labeling and human hints."""
    # 1. Exact DOI match
    bib_doi = normalize_doi(bib.doi)
    ref_doi = normalize_doi(ref.doi)
    if bib_doi and ref_doi and bib_doi == ref_doi:
        return 1.0, "doi_exact"

    # 2. Exact arXiv ID match
    if bib.extracted_arxiv_id and bib.extracted_arxiv_id == ref.ref_arxiv_id:
        return 1.0, "arxiv_id_exact"

    # 3. Title similarity + author + year
    b_title = clean_title(bib.title)
    r_title = clean_title(ref.title)
    if not b_title or not r_title:
        return 0.0, "missing_title"

    title_sim = fuzz.ratio(b_title, r_title) / 100.0
    b_surnames = extract_surnames(bib.authors)
    r_surnames = extract_surnames(ref.authors)
    first_author_match = bool(b_surnames and r_surnames and b_surnames[0] == r_surnames[0])
    year_diff: Optional[int] = (
        abs(bib.year - ref.year) if (bib.year is not None and ref.year is not None) else None
    )

    # Exact normalized title match (protect against very short generic titles)
    if b_title == r_title and len(b_title) >= 12:
        if year_diff is None or year_diff <= 2:
            return 0.99, "title_exact"

    # High title similarity (>= 0.95) + first author surname match + |delta_year| <= 1
    if title_sim >= 0.95 and first_author_match and (year_diff is not None and year_diff <= 1):
        return title_sim, "title95_author_year"

    # Heuristic hint score (below auto threshold)
    author_bonus = 0.05 if first_author_match else 0.0
    year_bonus = 0.03 if (year_diff is not None and year_diff <= 1) else 0.0
    return min(0.94, title_sim * 0.90 + author_bonus + year_bonus), "below_threshold"


def export_manual_labeling_template(
    papers: Sequence[PaperMatchingData],
    output_dir: Path,
    student_id: str,
    num_papers: int = 6,
    min_entries_per_paper: int = 20,
    min_refs_per_paper: int = 5,
    random_state: int = 42,
    export_excel: bool = True,
) -> Dict[str, Any]:
    """Select candidate papers and export a human-friendly CSV/Excel template for manual labeling."""
    output_dir.mkdir(parents=True, exist_ok=True)
    eligible = [
        p
        for p in papers
        if p.owner_student_id == str(student_id)
        and len(p.bib_entries) >= min_entries_per_paper
        and len(p.references) >= min_refs_per_paper
    ]
    if len(eligible) < num_papers:
        # Relax ref count slightly if corpus is small (e.g., fixtures), still prefer richest papers
        eligible = [
            p
            for p in papers
            if p.owner_student_id == str(student_id) and len(p.bib_entries) >= min_entries_per_paper
        ]

    # Deterministic selection: shuffle eligible papers with fixed seed, then take top num_papers
    rng = random.Random(random_state)
    eligible_sorted = sorted(eligible, key=lambda p: p.arxiv_id)
    rng.shuffle(eligible_sorted)
    selected = sorted(eligible_sorted[:num_papers], key=lambda p: p.arxiv_id)

    rows: List[Dict[str, Any]] = []
    ref_catalog: Dict[str, List[Dict[str, Any]]] = {}
    for paper in selected:
        ref_catalog[paper.arxiv_id] = [
            {
                "ref_arxiv_id": r.ref_arxiv_id,
                "title": r.title,
                "authors": "; ".join(r.authors[:4]),
                "year": r.year,
            }
            for r in paper.references
        ]
        for bib in paper.bib_entries:
            scored = []
            for ref in paper.references:
                sc, rule = _quick_pair_score(bib, ref)
                scored.append((sc, ref.ref_arxiv_id, ref.title, ref.year, rule))
            scored.sort(key=lambda x: (-x[0], x[1]))
            top3 = scored[:3]
            rows.append(
                {
                    "arxiv_id": paper.arxiv_id,
                    "owner_student_id": paper.owner_student_id,
                    "citation_key": bib.citation_key,
                    "bib_title": bib.title,
                    "bib_authors": "; ".join(bib.authors[:4]),
                    "bib_year": bib.year if bib.year is not None else "",
                    "bib_doi": bib.doi,
                    "suggested_cand_1": top3[0][1] if len(top3) > 0 else "",
                    "suggested_score_1": round(top3[0][0], 4) if len(top3) > 0 else 0.0,
                    "suggested_title_1": top3[0][2] if len(top3) > 0 else "",
                    "suggested_cand_2": top3[1][1] if len(top3) > 1 else "",
                    "suggested_title_2": top3[1][2] if len(top3) > 1 else "",
                    "suggested_cand_3": top3[2][1] if len(top3) > 2 else "",
                    "groundtruth_arxiv_id": "",
                    "annotator": student_id,
                    "confidence": "",
                    "note": "",
                }
            )

    df = pd.DataFrame(rows)
    csv_path = output_dir / f"manual_template_{student_id}.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    xlsx_path: Optional[Path] = None
    if export_excel:
        try:
            xlsx_path = output_dir / f"manual_template_{student_id}.xlsx"
            with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
                df.to_excel(writer, sheet_name="manual_labels", index=False)
                ref_rows = [
                    {"paper_arxiv_id": aid, **r}
                    for aid, rlist in ref_catalog.items()
                    for r in rlist
                ]
                pd.DataFrame(ref_rows).to_excel(writer, sheet_name="reference_catalog", index=False)
        except Exception:
            xlsx_path = None

    catalog_path = output_dir / f"manual_candidates_{student_id}.json"
    atomic_json(catalog_path, ref_catalog)

    return {
        "student_id": student_id,
        "selected_papers": [p.arxiv_id for p in selected],
        "num_papers": len(selected),
        "num_entries": len(rows),
        "csv_path": str(csv_path),
        "xlsx_path": str(xlsx_path) if xlsx_path else None,
        "catalog_path": str(catalog_path),
    }


def _normalize_groundtruth_cell(val: Any) -> Optional[str]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = str(val).strip()
    if s.lower() in NULL_TOKENS:
        return None
    return to_arxiv_id(s)


def load_manual_labels(
    manual_paths: Sequence[Path],
    papers_by_id: Dict[str, PaperMatchingData],
    strict_counts: bool = False,
    min_papers_per_student: int = 5,
    min_entries_per_paper: int = 20,
    min_entries_per_student: int = 100,
) -> pd.DataFrame:
    """Load and validate human-annotated CSV/Excel label files."""
    frames: List[pd.DataFrame] = []
    for path in manual_paths:
        if not path.is_file():
            raise FileNotFoundError(f"Manual label file not found: {path}")
        if path.suffix.lower() in {".xlsx", ".xls"}:
            df = pd.read_excel(path, sheet_name=0, dtype=str)
        else:
            df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        frames.append(df)

    if not frames:
        raise ValueError("No manual label files provided.")

    merged = pd.concat(frames, ignore_index=True)
    required = {"arxiv_id", "citation_key", "groundtruth_arxiv_id"}
    missing = required - set(merged.columns)
    if missing:
        raise ValueError(f"Manual label file missing required columns: {sorted(missing)}")

    records: List[Dict[str, Any]] = []
    seen_keys = set()
    for _, row in merged.iterrows():
        aid = to_arxiv_id(str(row["arxiv_id"]).strip())
        ckey = str(row["citation_key"]).strip()
        if not aid or not ckey or (aid, ckey) in seen_keys:
            continue
        seen_keys.add((aid, ckey))
        gt = _normalize_groundtruth_cell(row.get("groundtruth_arxiv_id"))
        paper = papers_by_id.get(aid)
        if paper is not None and gt is not None:
            valid_refs = {r.ref_arxiv_id for r in paper.references}
            if gt not in valid_refs:
                raise ValueError(
                    f"Manual label ({aid}, {ckey}) points to '{gt}' which is not in references.json"
                )
        owner = (
            paper.owner_student_id
            if paper is not None
            else str(row.get("owner_student_id") or "").strip()
        )
        records.append(
            {
                "arxiv_id": aid,
                "owner_student_id": owner,
                "citation_key": ckey,
                "groundtruth_arxiv_id": gt,
                "label_source": "manual",
                "match_rule": "manual_human",
                "annotator": str(row.get("annotator") or owner),
                "confidence": str(row.get("confidence") or ""),
                "note": str(row.get("note") or ""),
            }
        )

    out_df = pd.DataFrame(records)
    if strict_counts and not out_df.empty:
        for owner, grp in out_df.groupby("owner_student_id"):
            pub_counts = grp.groupby("arxiv_id")["citation_key"].nunique()
            if len(pub_counts) < min_papers_per_student:
                raise ValueError(
                    f"Student {owner} has only {len(pub_counts)} manual publications "
                    f"(required >= {min_papers_per_student})."
                )
            too_small = pub_counts[pub_counts < min_entries_per_paper]
            if not too_small.empty:
                raise ValueError(
                    f"Student {owner} has manual publications with < {min_entries_per_paper} entries: "
                    f"{too_small.to_dict()}"
                )
            if len(grp) < min_entries_per_student:
                raise ValueError(
                    f"Student {owner} has only {len(grp)} manual entries "
                    f"(required >= {min_entries_per_student})."
                )
    return out_df


def generate_auto_labels(
    papers: Sequence[PaperMatchingData],
    manual_arxiv_ids: set[str],
    auto_ratio: float = 0.10,
    min_auto_papers_per_student: int = 500,
    title_sim_threshold: float = 0.95,
    random_state: int = 42,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Apply high-precision rules to >= 10% of remaining publications per student.

    Every selected auto publication has ALL m of its BibTeX entries labeled (groundtruth or None).
    Publications with ambiguous ties under the high-precision rules are excluded before locking.
    """
    by_student: Dict[str, List[PaperMatchingData]] = {}
    for p in papers:
        if p.arxiv_id in manual_arxiv_ids:
            continue
        by_student.setdefault(p.owner_student_id, []).append(p)

    all_records: List[Dict[str, Any]] = []
    audit: Dict[str, Any] = {"by_student": {}}

    for owner in sorted(by_student):
        remaining = sorted(by_student[owner], key=lambda p: p.arxiv_id)
        total_remaining = len(remaining)
        target_count = max(
            min(min_auto_papers_per_student, total_remaining),
            math.ceil(total_remaining * auto_ratio),
        )

        # Deterministic shuffle so auto sample is unbiased across the ID range
        rng = random.Random(random_state + int(owner) if owner.isdigit() else random_state)
        shuffled = list(remaining)
        rng.shuffle(shuffled)

        selected_papers = 0
        excluded_no_bib = 0
        excluded_ambiguous = 0
        positive_entries = 0
        null_entries = 0
        rule_counts: Dict[str, int] = {}

        for paper in shuffled:
            if selected_papers >= target_count:
                break
            if not paper.bib_entries:
                excluded_no_bib += 1
                continue

            paper_rows: List[Dict[str, Any]] = []
            ambiguous = False
            for bib in paper.bib_entries:
                matches: List[Tuple[float, str, str]] = []
                for ref in paper.references:
                    score, rule = _quick_pair_score(bib, ref)
                    if rule in {"doi_exact", "arxiv_id_exact", "title_exact"}:
                        matches.append((score, ref.ref_arxiv_id, rule))
                    elif rule == "title95_author_year" and score >= title_sim_threshold:
                        matches.append((score, ref.ref_arxiv_id, rule))

                if len(matches) > 1:
                    # Check if one rule strictly dominates (e.g., exact DOI/arXiv over fuzzy)
                    exact_matches = [m for m in matches if m[2] in {"doi_exact", "arxiv_id_exact"}]
                    if len(exact_matches) == 1:
                        matches = exact_matches
                    else:
                        ambiguous = True
                        break

                if len(matches) == 1:
                    gt_id = matches[0][1]
                    rule_tag = matches[0][2]
                else:
                    gt_id = None
                    rule_tag = "auto_no_match"

                paper_rows.append(
                    {
                        "arxiv_id": paper.arxiv_id,
                        "owner_student_id": owner,
                        "citation_key": bib.citation_key,
                        "groundtruth_arxiv_id": gt_id,
                        "label_source": "auto",
                        "match_rule": rule_tag,
                        "annotator": "auto_heuristic_v1",
                        "confidence": "high",
                        "note": "",
                    }
                )

            if ambiguous:
                excluded_ambiguous += 1
                continue

            selected_papers += 1
            for r in paper_rows:
                all_records.append(r)
                rule_counts[r["match_rule"]] = rule_counts.get(r["match_rule"], 0) + 1
                if r["groundtruth_arxiv_id"] is not None:
                    positive_entries += 1
                else:
                    null_entries += 1

        audit["by_student"][owner] = {
            "remaining_non_manual": total_remaining,
            "target_auto_papers": target_count,
            "selected_auto_papers": selected_papers,
            "excluded_no_bib": excluded_no_bib,
            "excluded_ambiguous": excluded_ambiguous,
            "positive_entries": positive_entries,
            "null_entries": null_entries,
            "rule_counts": rule_counts,
        }

    return pd.DataFrame(all_records), audit


def build_publication_splits(
    labels_df: pd.DataFrame,
    random_state: int = 42,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Assign each publication strictly to train, valid, or test without leakage.

    Per student:
      - Test:  1 manual publication + 1 auto publication
      - Valid: 1 manual publication + 1 auto publication
      - Train: all remaining manual + auto publications
    """
    if labels_df.empty:
        raise ValueError("Cannot split an empty labels DataFrame.")

    pub_table = (
        labels_df[["arxiv_id", "owner_student_id", "label_source"]]
        .drop_duplicates()
        .sort_values(["owner_student_id", "label_source", "arxiv_id"])
    )

    # Ensure no paper appears as both manual and auto
    if pub_table["arxiv_id"].duplicated().any():
        dups = pub_table[pub_table["arxiv_id"].duplicated()]["arxiv_id"].tolist()
        raise ValueError(f"Publications appear in both manual and auto sets: {dups[:5]}")

    pub_to_partition: Dict[str, str] = {}
    manifest: Dict[str, Any] = {"random_state": random_state, "by_student": {}}

    for owner, grp in pub_table.groupby("owner_student_id", sort=True):
        manual_pubs = sorted(grp[grp["label_source"] == "manual"]["arxiv_id"].tolist())
        auto_pubs = sorted(grp[grp["label_source"] == "auto"]["arxiv_id"].tolist())

        if len(manual_pubs) < 3:
            raise ValueError(
                f"Student {owner} needs >= 3 manual publications for train/valid/test split "
                f"(found {len(manual_pubs)})."
            )
        if len(auto_pubs) < 3:
            raise ValueError(
                f"Student {owner} needs >= 3 auto publications for train/valid/test split "
                f"(found {len(auto_pubs)})."
            )

        rng = random.Random(random_state)
        manual_shuffled = list(manual_pubs)
        auto_shuffled = list(auto_pubs)
        rng.shuffle(manual_shuffled)
        rng.shuffle(auto_shuffled)

        test_pubs = [manual_shuffled[0], auto_shuffled[0]]
        valid_pubs = [manual_shuffled[1], auto_shuffled[1]]
        train_pubs = sorted(manual_shuffled[2:] + auto_shuffled[2:])

        for aid in test_pubs:
            pub_to_partition[aid] = "test"
        for aid in valid_pubs:
            pub_to_partition[aid] = "valid"
        for aid in train_pubs:
            pub_to_partition[aid] = "train"

        manifest["by_student"][str(owner)] = {
            "test": {"manual": manual_shuffled[0], "auto": auto_shuffled[0]},
            "valid": {"manual": manual_shuffled[1], "auto": auto_shuffled[1]},
            "train_count": len(train_pubs),
            "train_manual_count": len(manual_shuffled[2:]),
            "train_auto_count": len(auto_shuffled[2:]),
        }

    # Explicit leakage verification
    split_sets: Dict[str, set[str]] = {"train": set(), "valid": set(), "test": set()}
    for aid, part in pub_to_partition.items():
        split_sets[part].add(aid)

    assert not (split_sets["train"] & split_sets["valid"]), "Leakage between train and valid!"
    assert not (split_sets["train"] & split_sets["test"]), "Leakage between train and test!"
    assert not (split_sets["valid"] & split_sets["test"]), "Leakage between valid and test!"

    result_df = labels_df.copy()
    result_df["partition"] = result_df["arxiv_id"].map(pub_to_partition)
    if result_df["partition"].isna().any():
        raise ValueError("Some labeled publications were not assigned a partition.")

    manifest["totals"] = {k: len(v) for k, v in split_sets.items()}
    return result_df, manifest
