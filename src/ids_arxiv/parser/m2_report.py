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


def interactive_m2_dedup_html(snapshot: Dict[str, Any], hide_student_id: bool = True) -> str:
    """Self-contained interactive HTML/JS widget comparing Two-Level Deduplication in M2."""
    import html

    records = []
    tot = {
        "label": "Toàn nhóm (15.000 bài)",
        "raw_el": 0,
        "ded_el": 0,
        "mv_raw": 0,
        "mv_ded": 0,
        "raw_bib": 0,
        "ded_bib": 0,
        "pruned": 0,
        "rewritten": 0,
        "t1": 0,
        "t2": 0,
        "t3": 0,
    }
    for owner in OWNERS:
        o = (snapshot.get("owners") or {}).get(owner, {})
        tiers = o.get("bib_tier_counts") or {}
        row = {
            "label": member_label(owner, hide_student_id),
            "raw_el": int(o.get("raw_element_count") or 0),
            "ded_el": int(o.get("dedup_element_count") or 0),
            "mv_raw": int(o.get("multi_version_raw_element_count") or 0),
            "mv_ded": int(o.get("multi_version_dedup_element_count") or 0),
            "raw_bib": int(o.get("raw_bib_count") or 0),
            "ded_bib": int(o.get("dedup_bib_count") or 0),
            "pruned": int(o.get("uncited_bib_pruned_count") or 0),
            "rewritten": int(o.get("rewritten_cite_count") or 0),
            "t1": int(tiers.get("tier1_bib_raw") or 0),
            "t2": int(tiers.get("tier2_bibitem") or 0),
            "t3": int(tiers.get("tier3_manual") or 0),
        }
        records.append(row)
        for k in ("raw_el", "ded_el", "mv_raw", "mv_ded", "raw_bib", "ded_bib", "pruned", "rewritten", "t1", "t2", "t3"):
            tot[k] += row[k]
    records.append(tot)
    data_json = json.dumps(records, ensure_ascii=False)
    gen_at = html.escape(str(snapshot.get("generated_at", "")))
    return f"""
<div id="ids13-m2-dedup-widget" style="font-family:system-ui,-apple-system,sans-serif;border:1px solid #d0d7de;border-radius:8px;padding:16px;margin:14px 0;background:#ffffff;">
  <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:12px;">
    <div>
      <strong style="font-size:15px;">Biểu đồ tương tác Hiệu quả Khử trùng lặp 2 Cấp độ (M2)</strong>
      <div style="font-size:12px;color:#57606a;">Chọn cấp độ để so sánh Trước vs Sau Dedup và di chuột xem chi tiết · Snapshot: <code>{gen_at}</code></div>
    </div>
    <div style="display:flex;gap:8px;align-items:center;font-size:13px;">
      <label for="ids13-m2-dedup-mode">Cấp độ:</label>
      <select id="ids13-m2-dedup-mode" style="padding:4px 8px;border:1px solid #d0d7de;border-radius:4px;">
        <option value="all">Cấp 2: Full-text toàn tập</option>
        <option value="multi">Cấp 2: Bài đa phiên bản (v≥2)</option>
        <option value="bib">Cấp 1: BibTeX &amp; Đồng bộ \\cite</option>
      </select>
    </div>
  </div>
  <div id="ids13-m2-dedup-bars"></div>
  <div id="ids13-m2-dedup-tip" style="margin-top:10px;padding:8px 12px;border-radius:6px;background:#f6f8fa;border:1px solid #d0d7de;font-size:13px;min-height:22px;color:#24292f;">
    Di chuột vào các thanh để xem số lượng cắt giảm, mục .bib thừa đã lọc và số lệnh \\cite đổi key.
  </div>
</div>
<script>
(function() {{
  const data = {data_json};
  const sel = document.getElementById("ids13-m2-dedup-mode");
  const box = document.getElementById("ids13-m2-dedup-bars");
  const tip = document.getElementById("ids13-m2-dedup-tip");
  function pairFor(r, mode) {{
    if (mode === "multi") return [r.mv_raw, r.mv_ded, "phần tử (v≥2)"];
    if (mode === "bib") return [r.raw_bib, r.ded_bib, "mục BibTeX"];
    return [r.raw_el, r.ded_el, "phần tử"];
  }}
  function render() {{
    const mode = sel.value;
    box.innerHTML = "";
    const maxV = Math.max(1, ...data.map(r => pairFor(r, mode)[0]));
    data.forEach(r => {{
      const [before, after, unit] = pairFor(r, mode);
      const red = before > 0 ? (((before - after) / before) * 100).toFixed(2) : "0.00";
      const row = document.createElement("div");
      row.style.marginBottom = "12px";
      const hdr = document.createElement("div");
      hdr.style.cssText = "display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;";
      hdr.innerHTML = "<strong>" + r.label + "</strong><span style='color:#57606a;'>" + before.toLocaleString() + " → <strong style='color:#0d9488;'>" + after.toLocaleString() + " " + unit + " (-" + red + "%)</strong></span>";
      row.appendChild(hdr);
      const wrap = document.createElement("div");
      wrap.style.cssText = "display:flex;flex-direction:column;gap:4px;";
      [[before, "#94a3b8", "Trước Dedup"], [after, "#0d9488", "Sau Dedup"]].forEach(([v, col, stage]) => {{
        const track = document.createElement("div");
        track.style.cssText = "background:#f1f5f9;border-radius:4px;height:13px;overflow:hidden;cursor:pointer;";
        const bar = document.createElement("div");
        bar.style.cssText = "width:" + Math.max(1.5, (v / maxV) * 100) + "%;height:100%;background:" + col + ";transition:opacity .15s;";
        track.appendChild(bar);
        track.addEventListener("mouseenter", () => {{
          bar.style.opacity = "0.82";
          tip.innerHTML = "<strong>" + r.label + "</strong> (" + stage + "): <strong>" + v.toLocaleString() + " " + unit + "</strong> · Đã khử <strong>" + (before - after).toLocaleString() + "</strong> (" + red + "%) · Tỉa .bib thừa: <strong>" + r.pruned.toLocaleString() + "</strong> · Đổi key \\cite: <strong>" + r.rewritten.toLocaleString() + "</strong> · Tầng BibTeX (.bib / \\bibitem / viết tay): " + r.t1.toLocaleString() + " / " + r.t2.toLocaleString() + " / <strong>" + r.t3.toLocaleString() + "</strong>";
        }});
        track.addEventListener("mouseleave", () => {{ bar.style.opacity = "1"; }});
        wrap.appendChild(track);
      }});
      row.appendChild(wrap);
      box.appendChild(row);
    }});
  }}
  sel.addEventListener("change", render);
  render();
}})();
</script>
"""


def interactive_m2_elements_depth_html(snapshot: Dict[str, Any], hide_student_id: bool = True) -> str:
    """Self-contained interactive HTML/JS widget for M2 Element Kinds & Tree Depth distribution."""
    import html

    by_member: Dict[str, Dict[str, Any]] = {}
    all_kinds: Dict[str, int] = {}
    all_depths: Dict[str, int] = {}
    for owner in OWNERS:
        o = (snapshot.get("owners") or {}).get(owner, {})
        lbl = member_label(owner, hide_student_id)
        kc = {str(k): int(v) for k, v in (o.get("counts_by_kind") or {}).items()}
        dh = {str(k): int(v) for k, v in (o.get("depth_histogram") or {}).items()}
        by_member[lbl] = {"kinds": kc, "depths": dh}
        for k, v in kc.items():
            all_kinds[k] = all_kinds.get(k, 0) + v
        for d, v in dh.items():
            all_depths[d] = all_depths.get(d, 0) + v
    payload = {"ALL": {"kinds": all_kinds, "depths": all_depths}, **by_member}
    data_json = json.dumps(payload, ensure_ascii=False)
    gen_at = html.escape(str(snapshot.get("generated_at", "")))
    options_html = "".join(f'<option value="{html.escape(k)}">{html.escape(k)}</option>' for k in by_member)
    return f"""
<div id="ids13-m2-ed-widget" style="font-family:system-ui,-apple-system,sans-serif;border:1px solid #d0d7de;border-radius:8px;padding:16px;margin:14px 0;background:#ffffff;">
  <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:12px;">
    <div>
      <strong style="font-size:15px;">Biểu đồ tương tác Phân bố Phần tử &amp; Độ sâu Cây phân cấp (M2)</strong>
      <div style="font-size:12px;color:#57606a;">Lọc theo thành viên, chuyển thang tuyến tính/logarit và di chuột xem tỉ lệ · Snapshot: <code>{gen_at}</code></div>
    </div>
    <div style="display:flex;gap:8px;align-items:center;font-size:13px;">
      <label for="ids13-m2-ed-owner">Phạm vi:</label>
      <select id="ids13-m2-ed-owner" style="padding:4px 8px;border:1px solid #d0d7de;border-radius:4px;">
        <option value="ALL">Toàn nhóm (15.000 bài)</option>
        {options_html}
      </select>
      <label for="ids13-m2-ed-scale">Thang:</label>
      <select id="ids13-m2-ed-scale" style="padding:4px 8px;border:1px solid #d0d7de;border-radius:4px;">
        <option value="log">Logarit (dễ so sánh)</option>
        <option value="linear">Tuyến tính</option>
      </select>
    </div>
  </div>
  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;">
    <div><div style="font-size:13px;font-weight:600;margin-bottom:6px;color:#0f2942;">Loại phần tử (Deduplicated Elements)</div><div id="ids13-m2-ed-kinds"></div></div>
    <div><div style="font-size:13px;font-weight:600;margin-bottom:6px;color:#0f2942;">Độ sâu tối đa của cây (Max Tree Depth)</div><div id="ids13-m2-ed-depths"></div></div>
  </div>
  <div id="ids13-m2-ed-tip" style="margin-top:10px;padding:8px 12px;border-radius:6px;background:#f6f8fa;border:1px solid #d0d7de;font-size:13px;min-height:22px;color:#24292f;">
    Di chuột vào từng thanh để xem số lượng và tỉ lệ phần trăm chi tiết.
  </div>
</div>
<script>
(function() {{
  const payload = {data_json};
  const selOwner = document.getElementById("ids13-m2-ed-owner");
  const selScale = document.getElementById("ids13-m2-ed-scale");
  const kBox = document.getElementById("ids13-m2-ed-kinds");
  const dBox = document.getElementById("ids13-m2-ed-depths");
  const tip = document.getElementById("ids13-m2-ed-tip");
  function drawBars(target, entries, color, useLog, unitLabel) {{
    target.innerHTML = "";
    const total = entries.reduce((acc, e) => acc + e[1], 0) || 1;
    const maxV = Math.max(1, ...entries.map(e => e[1]));
    const maxLog = Math.log10(maxV + 1) || 1;
    entries.forEach(([name, val]) => {{
      const pct = ((val / total) * 100).toFixed(2);
      const wPct = useLog ? ((Math.log10(val + 1) / maxLog) * 100) : ((val / maxV) * 100);
      const row = document.createElement("div");
      row.style.cssText = "display:flex;align-items:center;gap:8px;margin-bottom:5px;font-size:12px;cursor:pointer;";
      row.innerHTML = "<span style='width:95px;text-align:right;color:#334155;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;'>" + name + "</span>" +
        "<div style='flex:1;background:#f1f5f9;border-radius:3px;height:14px;overflow:hidden;'><div style='width:" + Math.max(1.5, wPct) + "%;height:100%;background:" + color + ";'></div></div>" +
        "<span style='width:78px;text-align:right;color:#475569;font-variant-numeric:tabular-nums;'>" + val.toLocaleString() + "</span>";
      row.addEventListener("mouseenter", () => {{
        tip.innerHTML = "<strong>" + selOwner.options[selOwner.selectedIndex].text + "</strong> · <code>" + name + "</code>: <strong>" + val.toLocaleString() + " " + unitLabel + "</strong> (" + pct + "% tổng cộng)";
      }});
      target.appendChild(row);
    }});
  }}
  function render() {{
    const cur = payload[selOwner.value] || payload.ALL;
    const useLog = selScale.value === "log";
    const kinds = Object.entries(cur.kinds || {{}}).sort((a, b) => b[1] - a[1]);
    const depths = Object.entries(cur.depths || {{}}).sort((a, b) => Number(a[0]) - Number(b[0])).map(([d, v]) => ["Depth " + d, v]);
    drawBars(kBox, kinds, "#2563eb", useLog, "phần tử");
    drawBars(dBox, depths, "#0d9488", false, "bài báo");
  }}
  selOwner.addEventListener("change", render);
  selScale.addEventListener("change", render);
  render();
}})();
</script>
"""
