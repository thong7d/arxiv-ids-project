"""
Validator module for data integrity across all 3 milestones and Parquet exports.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pyarrow.parquet as pq

from .discovery import load_members, to_arxiv_id
from .schemas.hierarchy import HierarchyData
from .schemas.metadata import PaperMetadata, ReferenceItem
from .schemas.parquet import TABLE_SCHEMAS, BibtexEntryRow

FORBIDDEN_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".bmp", ".tiff", ".svg"}
ALLOWED_ELEMENT_KINDS = {
    "document",
    "chapter",
    "section",
    "subsection",
    "subsubsection",
    "paragraph",
    "list",
    "item",
    "sentence",
    "formula",
    "figure",
}


class ValidationError(Exception):
    pass


def validate_raw_paper(paper_dir: Path) -> Dict[str, Any]:
    """
    Validate raw crawler output for a single paper folder (e.g. data/raw/2509-01047/).
    Checks:
    - metadata.json validity
    - references.json validity
    - presence of version directories
    - NO forbidden image/binary files
    """
    results: Dict[str, Any] = {"paper_id": paper_dir.name, "valid": True, "errors": []}

    # 1. Check metadata.json
    meta_file = paper_dir / "metadata.json"
    if not meta_file.exists():
        results["errors"].append("Missing metadata.json")
    else:
        try:
            with open(meta_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            PaperMetadata.model_validate(data)
        except Exception as e:
            results["errors"].append(f"metadata.json invalid: {str(e)}")

    # 2. Check references.json
    refs_file = paper_dir / "references.json"
    if not refs_file.exists():
        results["errors"].append("Missing references.json")
    else:
        try:
            with open(refs_file, "r", encoding="utf-8") as f:
                refs_data = json.load(f)
            if not isinstance(refs_data, dict):
                results["errors"].append("references.json must be a JSON object (dict)")
            else:
                for k, v in refs_data.items():
                    ReferenceItem.model_validate(v)
        except Exception as e:
            results["errors"].append(f"references.json invalid: {str(e)}")

    # 3. Check version directories and figure filter
    version_dirs = [d for d in paper_dir.iterdir() if d.is_dir() and d.name.startswith("v")]
    if not version_dirs:
        results["errors"].append("No version directories (e.g. v1/) found")

    for vdir in version_dirs:
        for f in vdir.rglob("*"):
            if f.is_file() and f.suffix.lower() not in {".tex", ".bib"}:
                results["errors"].append(
                    f"Non-TeX/BibTeX file found in {vdir.name}: {f.name}"
                )

    if results["errors"]:
        results["valid"] = False

    return results


def validate_processed_paper(paper_dir: Path) -> Dict[str, Any]:
    """
    Validate processed parser output for a single paper folder (e.g. data/processed/2509-01047/).
    Checks:
    - hierarchy.json conforms to schema, tree has single root per version, no cycles
    - refs.bib exists
    """
    results: Dict[str, Any] = {"paper_id": paper_dir.name, "valid": True, "errors": []}

    # 1. Check hierarchy.json
    hier_file = paper_dir / "hierarchy.json"
    if not hier_file.exists():
        results["errors"].append("Missing hierarchy.json")
    else:
        try:
            with open(hier_file, "r", encoding="utf-8") as f:
                h_data = json.load(f)
            parsed_hier = HierarchyData.model_validate(h_data)

            if parsed_hier.element_kinds is not None:
                for eid in parsed_hier.elements:
                    ek = parsed_hier.element_kinds.get(eid)
                    if ek not in ALLOWED_ELEMENT_KINDS:
                        results["errors"].append(
                            f"Invalid or missing element_kind for '{eid}': {ek!r}"
                        )

            # Cycle, element membership, and single-root check per non-empty version
            for version_str, parent_map in parsed_hier.hierarchy.items():
                if not parent_map:
                    continue
                roots = set()
                has_cycle = False
                for child, parent in parent_map.items():
                    if not child or not parent or child == parent:
                        results["errors"].append(
                            f"Self-loop or empty parent in v{version_str}: {child!r} -> {parent!r}"
                        )
                        continue
                    if child not in parsed_hier.elements:
                        results["errors"].append(
                            f"Child '{child}' in v{version_str} missing from elements"
                        )
                    if parent not in parsed_hier.elements:
                        results["errors"].append(
                            f"Parent '{parent}' in v{version_str} missing from elements"
                        )
                    curr = child
                    visited = set()
                    while curr in parent_map and curr != parent_map[curr]:
                        if curr in visited:
                            results["errors"].append(
                                f"Cycle detected in v{version_str} hierarchy: {curr}"
                            )
                            has_cycle = True
                            break
                        visited.add(curr)
                        curr = parent_map[curr]
                    if not has_cycle and curr not in parent_map:
                        roots.add(curr)

                if not has_cycle and len(roots) != 1:
                    results["errors"].append(
                        f"Version v{version_str} must have exactly 1 root, found {len(roots)}: {sorted(roots)[:3]}"
                    )
                elif not has_cycle and len(roots) == 1 and parsed_hier.element_kinds is not None:
                    root_id = next(iter(roots))
                    if parsed_hier.element_kinds.get(root_id) != "document":
                        results["errors"].append(
                            f"Root '{root_id}' in v{version_str} must have kind 'document'"
                        )

        except Exception as e:
            results["errors"].append(f"hierarchy.json invalid: {str(e)}")

    # 2. Check refs.bib and optional bibtex_entries.json sidecar
    bib_file = paper_dir / "refs.bib"
    if not bib_file.exists():
        results["errors"].append("Missing refs.bib")

    bib_sidecar = paper_dir / "bibtex_entries.json"
    if bib_sidecar.is_file():
        try:
            entries_data = json.loads(bib_sidecar.read_text(encoding="utf-8"))
            if not isinstance(entries_data, list):
                results["errors"].append("bibtex_entries.json must be a JSON list")
            else:
                aid = to_arxiv_id(paper_dir.name)
                for idx, entry in enumerate(entries_data):
                    if not isinstance(entry, dict):
                        results["errors"].append(f"bibtex_entries.json[{idx}] must be an object")
                        continue
                    BibtexEntryRow.model_validate({"arxiv_id": aid, **entry})
        except Exception as e:
            results["errors"].append(f"bibtex_entries.json invalid: {str(e)}")

    if results["errors"]:
        results["valid"] = False

    return results


def validate_parquet_tables(
    export_dir: Path,
    student_id: Optional[str] = None,
    members_config: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Validate the 7 Parquet tables in export directory against PyArrow schemas and course constraints.
    Optionally verifies range isolation for student_id.
    """
    results: Dict[str, Any] = {"export_dir": str(export_dir), "valid": True, "table_checks": {}}

    target_tables = list(TABLE_SCHEMAS)

    for table_name in target_tables:
        data_table_path = export_dir / "data" / table_name
        table_path = export_dir / table_name
        parquet_files: List[Path] = []
        if data_table_path.is_dir():
            parquet_files = sorted(data_table_path.glob("*.parquet"))
        elif table_path.is_dir():
            parquet_files = sorted(table_path.glob("*.parquet"))
        elif table_path.with_suffix(".parquet").exists():
            parquet_files = [table_path.with_suffix(".parquet")]

        if not parquet_files:
            results["table_checks"][table_name] = {
                "valid": False,
                "error": f"Table files not found in {table_path}",
            }
            results["valid"] = False
            continue

        try:
            # Read first parquet file to inspect schema and metadata
            table = pq.read_table(parquet_files[0])
            expected_schema = TABLE_SCHEMAS[table_name]

            # Verify column existence and non-null constraints
            errors = []
            for field in expected_schema:
                if field.name not in table.schema.names:
                    errors.append(f"Missing column: {field.name}")
                else:
                    col = table[field.name]
                    if not field.nullable and col.null_count > 0:
                        errors.append(f"Column '{field.name}' contains {col.null_count} nulls but is non-null")

            if table_name == "predictions" and table.num_rows > 0:
                valid_partitions = {"train", "valid", "test"}
                bad_parts = {
                    str(p) for p in table["partition"].to_pylist() if str(p) not in valid_partitions
                }
                if bad_parts:
                    errors.append(f"Invalid partition values in predictions: {sorted(bad_parts)}")

            results["table_checks"][table_name] = {
                "valid": len(errors) == 0,
                "row_count": table.num_rows,
                "errors": errors,
            }
            if errors:
                results["valid"] = False

        except Exception as e:
            results["table_checks"][table_name] = {"valid": False, "error": str(e)}
            results["valid"] = False

    # Optional range isolation check for personal submission
    if student_id and members_config and results["valid"]:
        try:
            members = load_members(members_config)
            member = next((m for m in members if m.student_id == student_id), None)
            if member:
                for check_table in ("papers", "predictions"):
                    data_t_path = export_dir / "data" / check_table
                    flat_t_path = export_dir / check_table
                    if data_t_path.is_dir() and list(data_t_path.glob("*.parquet")):
                        p_files = sorted(data_t_path.glob("*.parquet"))
                    elif flat_t_path.is_dir() and list(flat_t_path.glob("*.parquet")):
                        p_files = sorted(flat_t_path.glob("*.parquet"))
                    elif (export_dir / f"{check_table}.parquet").exists():
                        p_files = [export_dir / f"{check_table}.parquet"]
                    else:
                        continue
                    for p_file in p_files:
                        t_tbl = pq.read_table(p_file, columns=["arxiv_id"])
                        arxiv_ids = t_tbl["arxiv_id"].to_pylist()
                        out_of_range = [aid for aid in arxiv_ids if not member.contains(aid)]
                        if out_of_range:
                            results["valid"] = False
                            results["range_isolation_error"] = (
                                f"Found {len(out_of_range)} rows in '{check_table}' outside student "
                                f"{student_id}'s assigned range: {out_of_range[:5]}"
                            )
                            break
                    if not results["valid"]:
                        break
        except Exception as e:
            results["valid"] = False
            results["range_isolation_error"] = str(e)

    return results


validate_hf_export = validate_parquet_tables
