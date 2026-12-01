"""Batch/multiprocess M2 parsing runner with per-paper timeouts, resume fingerprints, and benchmarking."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import queue
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..benchmark import BenchmarkSession
from ..discovery import load_members, to_arxiv_id, to_dir_id
from ..isolation import IsolatedService, TaskTimeout
from ..storage import atomic_json, utc_now
from ..validator import validate_processed_paper
from .bib_extractor import (
    BibScanResult,
    RawBibEntry,
    extract_citations_and_strip_bib_regions,
    extract_version_references,
)
from .compilation_path import ResolvedVersionSource, resolve_compilation_unit
from .deduplicator import (
    DraftNode,
    deduplicate_hierarchy_trees,
    deduplicate_references,
    format_bibtex,
)
from .hierarchy_builder import build_version_hierarchy

PARSER_VERSION = "2.0.0"


def _write_json_fast(path: Path, value: Any) -> None:
    """Atomic temp-rename JSON write without per-file hardware `fsync` overhead for high-volume M2 output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _read_json_safe(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def compute_input_fingerprint(raw_paper_dir: Path) -> str:
    """Compute a fast, deterministic fingerprint of a raw paper folder for safe `--resume`."""
    h = hashlib.sha256()
    h.update(f"parser={PARSER_VERSION}\n".encode("utf-8"))
    for meta_name in ("crawl_status.json", "metadata.json"):
        p = raw_paper_dir / meta_name
        if p.is_file():
            h.update(meta_name.encode("utf-8"))
            h.update(p.read_bytes())
    for vdir in sorted(
        (d for d in raw_paper_dir.iterdir() if d.is_dir() and d.name.startswith("v")),
        key=lambda d: d.name,
    ):
        for f in sorted(
            (x for x in vdir.rglob("*") if x.is_file() and x.suffix.lower() in {".tex", ".bib"}),
            key=lambda x: x.relative_to(raw_paper_dir).as_posix(),
        ):
            rel = f.relative_to(raw_paper_dir).as_posix()
            st = f.stat()
            h.update(f"{rel}:{st.st_size}\n".encode("utf-8"))
    return h.hexdigest()[:24]


def _discover_versions_and_states(
    raw_paper_dir: Path,
    crawl_status: Dict[str, Any],
) -> Tuple[List[int], Dict[str, str]]:
    """Determine all real versions `1..N` and their initial source state from M1 status + disk."""
    version_nums: Set[int] = set()
    raw_state_by_ver: Dict[int, str] = {}

    for ev in crawl_status.get("expected_versions") or []:
        if isinstance(ev, int) and ev >= 1:
            version_nums.add(ev)

    for vrec in crawl_status.get("versions") or []:
        if not isinstance(vrec, dict):
            continue
        vnum = vrec.get("version")
        if isinstance(vnum, int) and vnum >= 1:
            version_nums.add(vnum)
            st = str(vrec.get("state") or "")
            if vrec.get("is_pdf_only") or st == "pdf_only":
                raw_state_by_ver[vnum] = "pdf_only"
            elif st in {"not_found", "withdrawn", "not_found_404"}:
                raw_state_by_ver[vnum] = "not_found_404"
            elif st == "non_tex_source":
                raw_state_by_ver[vnum] = "non_tex_source"
            elif st == "downloaded":
                raw_state_by_ver[vnum] = "downloaded"

    for d in raw_paper_dir.iterdir():
        if d.is_dir() and d.name.startswith("v") and d.name[1:].isdigit():
            version_nums.add(int(d.name[1:]))

    if not version_nums:
        # Preserve at least version "1" as empty record for completely withdrawn publications
        version_nums.add(1)
        raw_state_by_ver.setdefault(1, "not_found_404")

    ordered = sorted(version_nums)
    initial_states: Dict[str, str] = {}
    for vnum in ordered:
        vdir = raw_paper_dir / f"v{vnum}"
        has_tex = vdir.is_dir() and any(
            f.is_file() and f.suffix.lower() == ".tex" for f in vdir.rglob("*")
        )
        if has_tex:
            initial_states[str(vnum)] = "downloaded"
        elif vnum in raw_state_by_ver and raw_state_by_ver[vnum] != "downloaded":
            initial_states[str(vnum)] = raw_state_by_ver[vnum]
        elif vdir.is_dir():
            initial_states[str(vnum)] = "pdf_only"
        else:
            initial_states[str(vnum)] = "not_found_404"

    return ordered, initial_states


def _fallback_title_for_version(metadata: Dict[str, Any], ver_str: str, dir_id: str) -> str:
    vmeta = (metadata.get("version_metadata") or {}).get(ver_str)
    if isinstance(vmeta, dict) and vmeta.get("title"):
        return str(vmeta["title"])
    if metadata.get("title"):
        return str(metadata["title"])
    return f"Publication {to_arxiv_id(dir_id)}"


def _write_fallback_failure_outputs(
    dir_id: str,
    out_paper_dir: Path,
    version_states: Dict[str, str],
    input_fp: str,
    started_mono: float,
    error_code: str,
    error_detail: str,
) -> Dict[str, Any]:
    """Ensure every assigned paper produces schema-valid empty records even on timeout/error."""
    out_paper_dir.mkdir(parents=True, exist_ok=True)
    if not version_states:
        version_states = {"1": "parse_failed"}
    hierarchy_payload = {
        "elements": {},
        "hierarchy": {k: {} for k in version_states},
        "version_states": version_states,
        "element_kinds": {},
    }
    _write_json_fast(out_paper_dir / "hierarchy.json", hierarchy_payload)
    (out_paper_dir / "refs.bib").write_text("", encoding="utf-8")
    _write_json_fast(out_paper_dir / "bibtex_entries.json", [])

    output_bytes = sum(
        (out_paper_dir / name).stat().st_size
        for name in ("hierarchy.json", "refs.bib", "bibtex_entries.json")
        if (out_paper_dir / name).is_file()
    )
    status = {
        "schema_version": 2,
        "parser_version": PARSER_VERSION,
        "arxiv_id": to_arxiv_id(dir_id),
        "dir_id": dir_id,
        "input_fingerprint": input_fp,
        "success": False,
        "has_tex_versions": any(v in {"downloaded", "parsed", "parse_failed"} for v in version_states.values()),
        "error_code": error_code,
        "error": error_detail,
        "version_states": version_states,
        "version_diagnostics": {},
        "raw_element_count": 0,
        "dedup_element_count": 0,
        "raw_bib_count": 0,
        "uncited_bib_pruned_count": 0,
        "dedup_bib_count": 0,
        "bib_tier_counts": {"tier1_bib_raw": 0, "tier2_bibitem": 0, "tier3_manual": 0},
        "rewritten_cite_count": 0,
        "unresolved_cite_keys": [],
        "tree_max_depth": 0,
        "counts_by_kind": {},
        "unhandled_macro_ratio": 0.0,
        "citation_contexts": {},
        "output_bytes": output_bytes,
        "elapsed_seconds": round(time.monotonic() - started_mono, 6),
        "updated_at": utc_now(),
    }
    _write_json_fast(out_paper_dir / "parse_status.json", status)
    return status


def parse_publication(
    raw_paper_dir: Path,
    out_paper_dir: Path,
    resume: bool = True,
) -> Dict[str, Any]:
    """Run the full 16-step Milestone 2 pipeline on a single publication directory."""
    started = time.monotonic()
    raw_paper_dir = Path(raw_paper_dir)
    out_paper_dir = Path(out_paper_dir)
    dir_id = raw_paper_dir.name
    input_fp = compute_input_fingerprint(raw_paper_dir) if raw_paper_dir.is_dir() else "missing"

    status_path = out_paper_dir / "parse_status.json"
    if resume and status_path.is_file():
        cached = _read_json_safe(status_path, {})
        if (
            isinstance(cached, dict)
            and cached.get("parser_version") == PARSER_VERSION
            and cached.get("input_fingerprint") == input_fp
            and (out_paper_dir / "bibtex_entries.json").is_file()
            and validate_processed_paper(out_paper_dir)["valid"]
        ):
            return {**cached, "cache_hit": True}

    if not raw_paper_dir.is_dir():
        return _write_fallback_failure_outputs(
            dir_id,
            out_paper_dir,
            {"1": "not_found_404"},
            input_fp,
            started,
            "missing_raw_directory",
            f"Raw directory {raw_paper_dir} not found",
        )

    metadata = _read_json_safe(raw_paper_dir / "metadata.json", {}) or {}
    crawl_status = _read_json_safe(raw_paper_dir / "crawl_status.json", {}) or {}
    ordered_versions, version_states = _discover_versions_and_states(raw_paper_dir, crawl_status)

    try:
        # Stage A: Resolve compilation path & scan bibliography regions per version
        resolved_by_ver: Dict[str, ResolvedVersionSource] = {}
        bib_scans_by_ver: Dict[str, BibScanResult] = {}
        all_cited_keys: Set[str] = set()
        any_nocite_star = False
        version_diagnostics: Dict[str, Any] = {}

        for vnum in ordered_versions:
            vstr = str(vnum)
            if version_states[vstr] != "downloaded":
                continue
            vdir = raw_paper_dir / f"v{vnum}"
            resolved = resolve_compilation_unit(vdir, paper_dir_id=dir_id)
            if not resolved.has_tex or not resolved.selected_root_file:
                version_states[vstr] = "non_tex_source"
                continue
            scan = extract_citations_and_strip_bib_regions(resolved.body, resolved.preamble)
            resolved_by_ver[vstr] = resolved
            bib_scans_by_ver[vstr] = scan
            all_cited_keys.update(scan.cited_keys)
            any_nocite_star = any_nocite_star or scan.has_nocite_star
            version_diagnostics[vstr] = {
                "selected_root_file": resolved.selected_root_file,
                "included_files": resolved.included_files,
                "ignored_orphan_files": resolved.ignored_orphan_files,
                "missing_includes": resolved.missing_includes,
                "encodings_used": resolved.encodings_used,
                "include_cycle_detected": resolved.include_cycle_detected,
                "path_traversal_blocked": resolved.path_traversal_blocked,
                "plain_tex_fallback": resolved.plain_tex_fallback,
                "expanded_macros_count": resolved.expanded_macros_count,
            }

        # Stage B: Extract 3-tier references across versions & deduplicate (Level 1)
        raw_bib_entries: List[RawBibEntry] = []
        agg_bib_tiers = {"tier1_bib_raw": 0, "tier2_bibitem": 0, "tier3_manual": 0}
        uncited_pruned_total = 0

        for vnum in ordered_versions:
            vstr = str(vnum)
            if vstr not in bib_scans_by_ver:
                continue
            v_entries, b_stats = extract_version_references(
                raw_paper_dir / f"v{vnum}",
                vstr,
                bib_scans_by_ver[vstr],
                all_cited_keys,
                any_nocite_star=any_nocite_star,
            )
            raw_bib_entries.extend(v_entries)
            agg_bib_tiers["tier1_bib_raw"] += b_stats["tier1_bib_raw"]
            agg_bib_tiers["tier2_bibitem"] += b_stats["tier2_bibitem"]
            agg_bib_tiers["tier3_manual"] += b_stats["tier3_manual"]
            uncited_pruned_total += b_stats["uncited_bib_pruned"]

        canonical_bibs, ver_key_map, fallback_key_map, ref_dedup_stats = deduplicate_references(
            raw_bib_entries
        )
        bib_text = format_bibtex(canonical_bibs)
        known_bib_keys = {entry["citation_key"] for entry in canonical_bibs}

        # Stage C: Build Dual-Stack trees per version & run Level-2 Full-Text + Merkle Deduplication
        version_roots: Dict[str, Optional[DraftNode]] = {}
        rewritten_cite_total = 0
        unhandled_ratios: List[float] = []

        for vnum in ordered_versions:
            vstr = str(vnum)
            if vstr not in resolved_by_ver:
                version_roots[vstr] = None
                continue
            resolved = resolved_by_ver[vstr]
            scan = bib_scans_by_ver[vstr]
            fb_title = _fallback_title_for_version(metadata, vstr, dir_id)
            root_node, rew_cnt, unhandled_ratio = build_version_hierarchy(
                stripped_body=scan.stripped_body,
                preamble=resolved.preamble,
                fallback_title=fb_title,
                version_str=vstr,
                ver_key_map=ver_key_map,
                fallback_key_map=fallback_key_map,
            )
            version_roots[vstr] = root_node
            version_states[vstr] = "parsed"
            if vstr in version_diagnostics:
                version_diagnostics[vstr]["empty_tex_body"] = len(root_node.children) == 0
            rewritten_cite_total += rew_cnt
            unhandled_ratios.append(unhandled_ratio)

        hierarchy_payload, tree_stats = deduplicate_hierarchy_trees(
            dir_id=dir_id,
            version_roots=version_roots,
            version_states=version_states,
            known_bib_keys=known_bib_keys,
        )

        # Persist all 4 contract files atomically without per-file hardware fsync bottleneck
        out_paper_dir.mkdir(parents=True, exist_ok=True)
        _write_json_fast(out_paper_dir / "hierarchy.json", hierarchy_payload)
        tmp_bib = out_paper_dir / f".refs.bib.{os.getpid()}.tmp"
        tmp_bib.write_text(bib_text, encoding="utf-8")
        tmp_bib.replace(out_paper_dir / "refs.bib")
        _write_json_fast(out_paper_dir / "bibtex_entries.json", canonical_bibs)

        val_res = validate_processed_paper(out_paper_dir)
        has_tex_vers = any(st == "parsed" for st in version_states.values())
        parse_ok = bool(val_res["valid"]) and (
            not has_tex_vers or tree_stats["dedup_element_count"] >= 1
        )

        output_bytes = sum(
            (out_paper_dir / name).stat().st_size
            for name in ("hierarchy.json", "refs.bib", "bibtex_entries.json")
            if (out_paper_dir / name).is_file()
        )

        status = {
            "schema_version": 2,
            "parser_version": PARSER_VERSION,
            "arxiv_id": to_arxiv_id(dir_id),
            "dir_id": dir_id,
            "input_fingerprint": input_fp,
            "success": parse_ok,
            "cache_hit": False,
            "has_tex_versions": has_tex_vers,
            "parsed_versions_count": sum(1 for st in version_states.values() if st == "parsed"),
            "total_versions_count": len(version_states),
            "error_code": None if parse_ok else "validation_failed",
            "error": None if parse_ok else "; ".join(val_res.get("errors", [])),
            "version_states": version_states,
            "version_diagnostics": version_diagnostics,
            "raw_element_count": tree_stats["raw_element_count"],
            "dedup_element_count": tree_stats["dedup_element_count"],
            "raw_bib_count": ref_dedup_stats["raw_bib_count"],
            "uncited_bib_pruned_count": uncited_pruned_total,
            "dedup_bib_count": ref_dedup_stats["dedup_bib_count"],
            "bib_tier_counts": agg_bib_tiers,
            "rewritten_cite_count": rewritten_cite_total,
            "unresolved_cite_keys": tree_stats["unresolved_cite_keys"],
            "tree_max_depth": tree_stats["tree_max_depth"],
            "counts_by_kind": tree_stats["counts_by_kind"],
            "unhandled_macro_ratio": round(
                sum(unhandled_ratios) / len(unhandled_ratios), 6
            )
            if unhandled_ratios
            else 0.0,
            "citation_contexts": tree_stats["citation_contexts"],
            "output_bytes": output_bytes,
            "elapsed_seconds": round(time.monotonic() - started, 6),
            "updated_at": utc_now(),
        }
        _write_json_fast(status_path, status)
        return status

    except Exception as exc:
        for k, v in list(version_states.items()):
            if v == "downloaded":
                version_states[k] = "parse_failed"
        return _write_fallback_failure_outputs(
            dir_id=dir_id,
            out_paper_dir=out_paper_dir,
            version_states=version_states,
            input_fp=input_fp,
            started_mono=started,
            error_code=type(exc).__name__,
            error_detail=str(exc),
        )


def _select_target_papers(
    input_dir: Path,
    manifest_path: Optional[Path] = None,
    student_id: Optional[str] = None,
    members_config: Optional[Path] = None,
    limit: Optional[int] = None,
) -> List[str]:
    """Return ordered list of `dir_id`s (`2509-01047`, ...) to process."""
    if manifest_path is not None and manifest_path.is_file():
        import pandas as pd

        df = pd.read_parquet(manifest_path)
        if student_id:
            df = df[df["owner_student_id"].astype(str) == str(student_id)]
        dir_ids = [
            str(r.dir_id) if hasattr(r, "dir_id") else to_dir_id(str(r.arxiv_id))
            for r in df.itertuples()
        ]
    else:
        member = None
        if student_id and members_config and members_config.is_file():
            members = load_members(members_config)
            member = next((m for m in members if m.student_id == str(student_id)), None)
        dir_ids = []
        if input_dir.is_dir():
            for d in sorted(input_dir.iterdir(), key=lambda p: p.name):
                if not d.is_dir() or d.name.startswith("."):
                    continue
                if member is not None and not member.contains(to_arxiv_id(d.name)):
                    continue
                dir_ids.append(d.name)

    if limit is not None and limit >= 0:
        dir_ids = dir_ids[:limit]
    return dir_ids


def run_parsing_pipeline(
    input_dir: Path,
    output_dir: Path,
    manifest_path: Optional[Path] = None,
    student_id: Optional[str] = None,
    members_config: Optional[Path] = Path("configs/members.csv"),
    resume: bool = True,
    workers: int = 1,
    paper_timeout: float = 60.0,
    limit: Optional[int] = None,
    benchmark_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run Milestone 2 parsing across a corpus with optional multiprocessing, timeouts, and benchmarking."""
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    bdir = Path(benchmark_dir) if benchmark_dir else (output_dir.parent / "benchmark_m2")

    target_dir_ids = _select_target_papers(
        input_dir=input_dir,
        manifest_path=manifest_path,
        student_id=student_id,
        members_config=members_config,
        limit=limit,
    )

    started = time.monotonic()
    results: List[Dict[str, Any]] = []

    with BenchmarkSession(bdir, campaign="m2-parse") as bench:
        bench.record.update(
            stage="parse",
            parser_version=PARSER_VERSION,
            student_id=student_id,
            selected_publications=len(target_dir_ids),
            workers=workers,
            resume=resume,
        )

        if workers <= 1 or len(target_dir_ids) <= 2:
            for idx, dir_id in enumerate(target_dir_ids, start=1):
                res = parse_publication(input_dir / dir_id, output_dir / dir_id, resume=resume)
                results.append(res)
                bench.event(
                    {
                        "kind": "parse_paper",
                        "arxiv_id": res["arxiv_id"],
                        "success": res["success"],
                        "cache_hit": res.get("cache_hit", False),
                        "elapsed_seconds": res.get("elapsed_seconds", 0.0),
                    }
                )
                if idx % 100 == 0 or idx == len(target_dir_ids):
                    elap = time.monotonic() - started
                    print(
                        f"[M2] {idx}/{len(target_dir_ids)} ({100.0 * idx / len(target_dir_ids):.1f}%) "
                        f"| elapsed={elap:.1f}s | rate={elap / idx:.3f}s/paper",
                        flush=True,
                    )
        else:
            # Persistent isolated subprocess workers with TRUE per-paper wall-clock timeout:
            # if any paper hangs in regex/AST, IsolatedService kills & respawns only that child!
            env = dict(os.environ)
            src_root = str(Path(__file__).resolve().parents[2])
            env["PYTHONPATH"] = src_root + os.pathsep + env.get("PYTHONPATH", "")

            service_pool: "queue.Queue[IsolatedService]" = queue.Queue()
            all_services: List[IsolatedService] = []
            for _ in range(workers):
                svc = IsolatedService(
                    "ids_arxiv.parser.worker",
                    timeout=paper_timeout,
                    environment=env,
                )
                all_services.append(svc)
                service_pool.put(svc)

            def _run_isolated(did: str) -> Dict[str, Any]:
                svc = service_pool.get()
                t0 = time.monotonic()
                try:
                    return svc.call(
                        {
                            "action": "parse",
                            "raw_dir": str(input_dir / did),
                            "out_dir": str(output_dir / did),
                            "resume": resume,
                        },
                        timeout=paper_timeout,
                    )
                except TaskTimeout:
                    return _write_fallback_failure_outputs(
                        dir_id=did,
                        out_paper_dir=output_dir / did,
                        version_states={"1": "parse_failed"},
                        input_fp="timeout",
                        started_mono=t0,
                        error_code="TimeoutError",
                        error_detail=f"Exceeded {paper_timeout}s per-paper parse budget (worker killed & respawned)",
                    )
                except Exception as exc:
                    return _write_fallback_failure_outputs(
                        dir_id=did,
                        out_paper_dir=output_dir / did,
                        version_states={"1": "parse_failed"},
                        input_fp="worker_error",
                        started_mono=t0,
                        error_code=type(exc).__name__,
                        error_detail=str(exc),
                    )
                finally:
                    service_pool.put(svc)

            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                    for idx, res in enumerate(pool.map(_run_isolated, target_dir_ids), start=1):
                        results.append(res)
                        bench.event(
                            {
                                "kind": "parse_paper",
                                "arxiv_id": res["arxiv_id"],
                                "success": res["success"],
                                "cache_hit": res.get("cache_hit", False),
                                "elapsed_seconds": res.get("elapsed_seconds", 0.0),
                            }
                        )
                        if idx % 100 == 0 or idx == len(target_dir_ids):
                            elap = time.monotonic() - started
                            print(
                                f"[M2] {idx}/{len(target_dir_ids)} ({100.0 * idx / len(target_dir_ids):.1f}%) "
                                f"| elapsed={elap:.1f}s | rate={elap / idx:.3f}s/paper",
                                flush=True,
                            )
            finally:
                for svc in all_services:
                    svc.close()

    wall_seconds = time.monotonic() - started
    tex_papers = [r for r in results if r.get("has_tex_versions")]
    multi_ver_papers = [r for r in tex_papers if r.get("parsed_versions_count", 0) >= 2]

    raw_elems_all = sum(int(r.get("raw_element_count", 0)) for r in results)
    dedup_elems_all = sum(int(r.get("dedup_element_count", 0)) for r in results)
    raw_elems_multi = sum(int(r.get("raw_element_count", 0)) for r in multi_ver_papers)
    dedup_elems_multi = sum(int(r.get("dedup_element_count", 0)) for r in multi_ver_papers)

    raw_bib_all = sum(int(r.get("raw_bib_count", 0)) for r in results)
    dedup_bib_all = sum(int(r.get("dedup_bib_count", 0)) for r in results)
    output_bytes_all = sum(int(r.get("output_bytes", 0)) for r in results)

    version_state_totals: Dict[str, int] = {}
    kind_totals: Dict[str, int] = {}
    for r in results:
        for vst in (r.get("version_states") or {}).values():
            version_state_totals[vst] = version_state_totals.get(vst, 0) + 1
        for kname, cnt in (r.get("counts_by_kind") or {}).items():
            kind_totals[kname] = kind_totals.get(kname, 0) + int(cnt)

    summary = {
        "parser_version": PARSER_VERSION,
        "student_id": student_id,
        "total_publications": len(target_dir_ids),
        "processed_publications": len(results),
        "success_publications": sum(1 for r in results if r.get("success")),
        "tex_publications": len(tex_papers),
        "tex_parse_success_publications": sum(1 for r in tex_papers if r.get("success")),
        "tex_parse_success_rate": (
            sum(1 for r in tex_papers if r.get("success")) / len(tex_papers)
            if tex_papers
            else None
        ),
        "multi_version_tex_publications": len(multi_ver_papers),
        "cache_hits": sum(1 for r in results if r.get("cache_hit")),
        "version_state_counts": version_state_totals,
        "raw_element_count": raw_elems_all,
        "dedup_element_count": dedup_elems_all,
        "element_dedup_reduction_ratio_all": (
            (raw_elems_all - dedup_elems_all) / raw_elems_all if raw_elems_all > 0 else 0.0
        ),
        "multi_version_raw_element_count": raw_elems_multi,
        "multi_version_dedup_element_count": dedup_elems_multi,
        "element_dedup_reduction_ratio_multi_version": (
            (raw_elems_multi - dedup_elems_multi) / raw_elems_multi
            if raw_elems_multi > 0
            else 0.0
        ),
        "raw_bib_count": raw_bib_all,
        "dedup_bib_count": dedup_bib_all,
        "bib_dedup_reduction_ratio": (
            (raw_bib_all - dedup_bib_all) / raw_bib_all if raw_bib_all > 0 else 0.0
        ),
        "rewritten_cite_count": sum(int(r.get("rewritten_cite_count", 0)) for r in results),
        "counts_by_kind": kind_totals,
        "wall_seconds": round(wall_seconds, 4),
        "mean_seconds_per_publication": (
            round(wall_seconds / len(results), 6) if results else None
        ),
        "peak_process_tree_rss_bytes": bench.peak_ram,
        "total_output_bytes": output_bytes_all,
        "benchmark_session_id": bench.session_id,
        "updated_at": utc_now(),
    }
    suffix = f"-{student_id}" if student_id else ""
    atomic_json(output_dir / f"parse_summary{suffix}.json", summary)
    return summary
