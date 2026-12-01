"""Read-only Milestone 2 report snapshot builder, tables, and dynamic figures for Jupyter Book."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..m1_report import OWNERS, member_label
from ..storage import utc_now


def summarize_owner_processed(
    owner: str,
    processed_dir: Path,
    expected_count: int = 5000,
    benchmark_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Aggregate sanitized M2 statistics from `parse_status.json` markers in `processed_dir`."""
    processed_dir = Path(processed_dir)
    status_files = (
        sorted(processed_dir.glob("*/parse_status.json")) if processed_dir.is_dir() else []
    )

    observed = 0
    success_pubs = 0
    tex_pubs = 0
    tex_success_pubs = 0
    multi_ver_pubs = 0

    ver_states: Dict[str, int] = {}
    kind_counts: Dict[str, int] = {}
    depth_hist: Dict[str, int] = {}
    error_codes: Dict[str, int] = {}
    tier_totals = {"tier1_bib_raw": 0, "tier2_bibitem": 0, "tier3_manual": 0}

    raw_elems = dedup_elems = 0
    multi_raw_elems = multi_dedup_elems = 0
    raw_bibs = dedup_bibs = uncited_pruned = rewritten_cites = 0
    output_bytes = 0
    latencies: List[float] = []

    for sf in status_files:
        try:
            st = json.loads(sf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(st, dict):
            continue
        observed += 1
        ok = bool(st.get("success"))
        has_tex = bool(st.get("has_tex_versions"))
        parsed_vers = int(st.get("parsed_versions_count", 0))
        success_pubs += int(ok)
        if has_tex:
            tex_pubs += 1
            tex_success_pubs += int(ok)
        if parsed_vers >= 2:
            multi_ver_pubs += 1
            multi_raw_elems += int(st.get("raw_element_count", 0))
            multi_dedup_elems += int(st.get("dedup_element_count", 0))

        raw_elems += int(st.get("raw_element_count", 0))
        dedup_elems += int(st.get("dedup_element_count", 0))
        raw_bibs += int(st.get("raw_bib_count", 0))
        dedup_bibs += int(st.get("dedup_bib_count", 0))
        uncited_pruned += int(st.get("uncited_bib_pruned_count", 0))
        rewritten_cites += int(st.get("rewritten_cite_count", 0))
        output_bytes += int(st.get("output_bytes", 0))

        elap = st.get("elapsed_seconds")
        if isinstance(elap, (int, float)) and elap >= 0:
            latencies.append(float(elap))

        depth = int(st.get("tree_max_depth", 0))
        if has_tex and depth > 0:
            depth_hist[str(depth)] = depth_hist.get(str(depth), 0) + 1

        if not ok and st.get("error_code"):
            ec = str(st["error_code"])
            error_codes[ec] = error_codes.get(ec, 0) + 1

        for vst in (st.get("version_states") or {}).values():
            ver_states[str(vst)] = ver_states.get(str(vst), 0) + 1

        for kname, cnt in (st.get("counts_by_kind") or {}).items():
            kind_counts[str(kname)] = kind_counts.get(str(kname), 0) + int(cnt)

        for tkey in tier_totals:
            tier_totals[tkey] += int((st.get("bib_tier_counts") or {}).get(tkey, 0))

    bench_info: Dict[str, Any] = {}
    if benchmark_summary:
        bench_info = {
            "wall_seconds": benchmark_summary.get("wall_seconds"),
            "mean_seconds_per_publication": benchmark_summary.get("mean_seconds_per_publication"),
            "peak_process_tree_rss_bytes": benchmark_summary.get("peak_process_tree_rss_bytes"),
        }
    else:
        summary_file = processed_dir / f"parse_summary-{owner}.json"
        if not summary_file.is_file():
            summary_file = processed_dir / "parse_summary.json"
        if summary_file.is_file():
            try:
                loaded_sum = json.loads(summary_file.read_text(encoding="utf-8"))
                bench_info = {
                    "wall_seconds": loaded_sum.get("wall_seconds"),
                    "mean_seconds_per_publication": loaded_sum.get("mean_seconds_per_publication"),
                    "peak_process_tree_rss_bytes": loaded_sum.get("peak_process_tree_rss_bytes"),
                }
            except (OSError, ValueError):
                pass

    return {
        "owner": owner,
        "expected_publications": expected_count,
        "observed_publications": observed,
        "success_publications": success_pubs,
        "tex_publications": tex_pubs,
        "tex_success_publications": tex_success_pubs,
        "tex_parse_success_rate": (tex_success_pubs / tex_pubs) if tex_pubs > 0 else None,
        "multi_version_tex_publications": multi_ver_pubs,
        "version_state_counts": ver_states,
        "counts_by_kind": kind_counts,
        "depth_histogram": depth_hist,
        "error_codes": error_codes,
        "bib_tier_counts": tier_totals,
        "raw_element_count": raw_elems,
        "dedup_element_count": dedup_elems,
        "multi_version_raw_element_count": multi_raw_elems,
        "multi_version_dedup_element_count": multi_dedup_elems,
        "raw_bib_count": raw_bibs,
        "uncited_bib_pruned_count": uncited_pruned,
        "dedup_bib_count": dedup_bibs,
        "rewritten_cite_count": rewritten_cites,
        "output_bytes": output_bytes,
        "mean_paper_parse_seconds": (sum(latencies) / len(latencies)) if latencies else None,
        "median_paper_parse_seconds": statistics.median(latencies) if latencies else None,
        "benchmark": bench_info,
    }


def make_m2_snapshot(owner_summaries: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Create a validated, sanitized M2 report snapshot JSON object."""
    owners_out: Dict[str, Dict[str, Any]] = {}
    for owner in OWNERS:
        owners_out[owner] = owner_summaries.get(owner) or summarize_owner_processed(
            owner, Path("__nonexistent__")
        )
    return {
        "schema_version": 1,
        "stage": "m2_parsing",
        "generated_at": utc_now(),
        "owners": owners_out,
    }


def load_m2_snapshot(path: Path) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or data.get("stage") != "m2_parsing":
        raise ValueError("Unsupported M2 report snapshot format")
    return data


def m2_coverage_table(snapshot: Dict[str, Any], hide_student_id: bool = True):
    """Build DataFrame summarizing M2 parse coverage and version state breakdown per owner."""
    import pandas as pd

    idx_col = "Thành viên" if hide_student_id else "MSSV"
    rows = []
    for owner in OWNERS:
        item = snapshot["owners"].get(owner, {})
        vs = item.get("version_state_counts") or {}
        rate = item.get("tex_parse_success_rate")
        rows.append(
            {
                idx_col: member_label(owner, hide_student_id),
                "Được giao": item.get("expected_publications", 5000),
                "Đã xử lý M2": item.get("observed_publications", 0),
                "Có nguồn TeX": item.get("tex_publications", 0),
                "Đa phiên bản (v≥2)": item.get("multi_version_tex_publications", 0),
                "Version đã parse": vs.get("parsed", 0),
                "Version PDF-only/404": vs.get("pdf_only", 0)
                + vs.get("not_found_404", 0)
                + vs.get("non_tex_source", 0),
                "Tỉ lệ parse TeX (%)": round(rate * 100, 2) if isinstance(rate, float) else None,
            }
        )
    return pd.DataFrame(rows)


def m2_dedup_table(snapshot: Dict[str, Any], hide_student_id: bool = True):
    """Build DataFrame illustrating Two-Level Deduplication (BibTeX & Full-text)."""
    import pandas as pd

    idx_col = "Thành viên" if hide_student_id else "MSSV"
    rows = []
    for owner in OWNERS:
        item = snapshot["owners"].get(owner, {})
        raw_e = item.get("raw_element_count", 0)
        ded_e = item.get("dedup_element_count", 0)
        m_raw = item.get("multi_version_raw_element_count", 0)
        m_ded = item.get("multi_version_dedup_element_count", 0)
        raw_b = item.get("raw_bib_count", 0)
        ded_b = item.get("dedup_bib_count", 0)
        rows.append(
            {
                idx_col: member_label(owner, hide_student_id),
                "Elements trước dedup": raw_e,
                "Elements sau dedup": ded_e,
                "Giảm toàn tập (%)": round(100.0 * (raw_e - ded_e) / raw_e, 2) if raw_e else None,
                "Giảm trên bài v≥2 (%)": round(100.0 * (m_raw - m_ded) / m_raw, 2)
                if m_raw
                else None,
                "BibTeX trước dedup": raw_b,
                "BibTeX sau dedup": ded_b,
                "Giảm BibTeX (%)": round(100.0 * (raw_b - ded_b) / raw_b, 2) if raw_b else None,
                "Lệnh \\cite đổi key": item.get("rewritten_cite_count", 0),
            }
        )
    return pd.DataFrame(rows)


def m2_benchmark_table(snapshot: Dict[str, Any], hide_student_id: bool = True):
    """Build DataFrame reporting Colab CPU wall time, s/paper, Peak RAM, and output storage."""
    import pandas as pd

    idx_col = "Thành viên" if hide_student_id else "MSSV"
    rows = []
    for owner in OWNERS:
        item = snapshot["owners"].get(owner, {})
        bench = item.get("benchmark") or {}
        wall = bench.get("wall_seconds")
        peak_rss = bench.get("peak_process_tree_rss_bytes")
        out_bytes = item.get("output_bytes", 0)
        mean_s = bench.get("mean_seconds_per_publication") or item.get("mean_paper_parse_seconds")
        med_s = item.get("median_paper_parse_seconds")
        rows.append(
            {
                idx_col: member_label(owner, hide_student_id),
                "Wall time (giây)": round(wall, 2) if isinstance(wall, (int, float)) else None,
                "Trung bình (giây/bài)": round(mean_s, 4)
                if isinstance(mean_s, (int, float))
                else None,
                "Trung vị (giây/bài)": round(med_s, 4)
                if isinstance(med_s, (int, float))
                else None,
                "Peak RAM (MB)": round(peak_rss / (1024 * 1024), 1)
                if isinstance(peak_rss, (int, float)) and peak_rss > 0
                else None,
                "Dung lượng Output (MB)": round(out_bytes / (1024 * 1024), 2)
                if out_bytes > 0
                else None,
            }
        )
    return pd.DataFrame(rows)


def m2_elements_and_depth_figure(snapshot: Dict[str, Any]):
    """Generate a 2-panel matplotlib figure (Element Kinds & Max Tree Depth) at book compile time."""
    import matplotlib.pyplot as plt

    kind_totals: Dict[str, int] = {}
    depth_totals: Dict[int, int] = {}
    for owner in OWNERS:
        item = snapshot["owners"].get(owner, {})
        for k, v in (item.get("counts_by_kind") or {}).items():
            kind_totals[k] = kind_totals.get(k, 0) + int(v)
        for d_str, v in (item.get("depth_histogram") or {}).items():
            if str(d_str).isdigit():
                depth_totals[int(d_str)] = depth_totals.get(int(d_str), 0) + int(v)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.5))

    if kind_totals:
        ordered_kinds = sorted(kind_totals.items(), key=lambda kv: kv[1], reverse=True)
        labels = [k for k, _ in ordered_kinds]
        vals = [v for _, v in ordered_kinds]
        ax1.barh(labels[::-1], vals[::-1], color="#2563eb")
        ax1.set_title("Phân bố phần tử theo loại (Deduplicated Elements)")
        ax1.set_xlabel("Số lượng phần tử")
    else:
        ax1.text(0.5, 0.5, "Chưa có dữ liệu phần tử", ha="center", va="center")
        ax1.set_title("Phân bố phần tử theo loại")

    if depth_totals:
        depths = sorted(depth_totals.keys())
        d_vals = [depth_totals[d] for d in depths]
        ax2.bar([str(d) for d in depths], d_vals, color="#0d9488")
        ax2.set_title("Phân bố độ sâu cây phân cấp (Max Tree Depth)")
        ax2.set_xlabel("Độ sâu tối đa của cây")
        ax2.set_ylabel("Số bài báo")
    else:
        ax2.text(0.5, 0.5, "Chưa có dữ liệu độ sâu", ha="center", va="center")
        ax2.set_title("Phân bố độ sâu cây phân cấp")

    fig.tight_layout()
    return fig
