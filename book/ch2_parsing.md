---
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  display_name: Python 3
  language: python
  name: python3
---

# Chương 2: Phân tích Phân cấp & Chuẩn hóa (Milestone 2 — Parsing & Standardization)

## 2.1. Kiến trúc Giải thuật Phân tích Cấu trúc Tài liệu

Pipeline phân tích cú pháp của nhóm (`src/ids_arxiv/parser/`) vận hành hoàn toàn offline trên **Google Colab CPU**, biến đổi kho mã nguồn `.tex`/`.bib` từ Milestone 1 thành cấu trúc cây phân cấp chuẩn hóa (`hierarchy.json`) và tệp trích dẫn hợp nhất (`refs.bib`):

1. **Phát hiện Luồng Biên dịch Chính (`compilation_path.py`):**
   - Đọc an toàn đa bảng mã (`utf-8-sig` → `cp1252` → `latin-1`), lọc bỏ comment `%` (bảo toàn `\%` và vùng nguyên văn `verbatim`/`\url`).
   - Chấm điểm tất định tìm tệp gốc (ưu tiên `\documentclass` chính, `\begin{document}`, bậc vào `in_degree == 0`, loại bỏ tệp con `subfiles`/`standalone` và các tệp nháp mồ côi).
   - Giải quyết đệ quy `\input` (cả dạng có ngoặc và cú pháp TeX cổ không ngoặc), `\include`, `\subfile`, `\import`/`\subimport` kèm chống chu trình (`include_cycle_detected`) và mở rộng có kiểm soát các macro cấu trúc/toán đơn giản ở preamble.
2. **Dựng Cây Phân cấp Dual-Stack (`hierarchy_builder.py`):**
   - Tách biệt ngăn xếp đề mục (`heading_stack`: `document < part < chapter < section < subsection < subsubsection < paragraph < subparagraph`) và ngăn xếp môi trường đóng–mở (`env_stack`: `itemize`/`enumerate`/`description`, `item`, `abstract`, `acks`, `theorem`/`proof`) để văn bản sau `\end{itemize}` không bao giờ bị rò vào `\item` cuối.
   - **Nút lá (Smallest Elements):** chỉ gồm 3 loại `sentence`, `formula` và `figure` (trong đó mọi môi trường bảng `table`/`longtable` được quy về `kind="figure"` theo đúng đặc tả đề bài).
   - **Loại trừ & Bao gồm:** cắt toàn bộ phần Tài liệu tham khảo (`thebibliography`, `\bibliography`, `\section*{References}`) khỏi cây `hierarchy.json`; giữ nguyên `Acknowledgements` và `Appendices` (kể cả `\section*`).
   - **Bảo toàn lịch sử phiên bản rỗng:** các phiên bản `pdf_only` hoặc bị tác giả rút (`HTTP 404`) được giữ nguyên khóa phiên bản với ánh xạ rỗng (`"2": {}`) kèm `version_states`.
3. **Chuẩn hóa Toán học & Tách câu có Che chắn (`normalizer.py`, `sentence_splitter.py`):**
   - Chuẩn hóa toàn bộ toán nội dòng (`\(...\)`, `\ensuremath{...}`) về `$...$` (phân biệt `\$` tiền tệ) và toán khối (`$$...$$`, `\[...\]`, `align`, `gather`, `eqnarray`...) về `\begin{equation}...\end{equation}` (phân biệt `\\[2pt]`).
   - Che placeholder cho `$...$`, `\cite`, `\ref`, `\url` và tách riêng `\footnote{...}` trước khi dọn lệnh bố cục rác (`\centering`, `[htpb]`, `\midrule`) và tách câu chống cắt nhầm viết tắt học thuật (`e.g.`, `i.e.`, `et al.`, `Fig.`, `Eq.`).
4. **Bóc tách BibTeX 3 Tầng & Khử Trùng lặp 2 Cấp độ (`bib_extractor.py`, `deduplicator.py`):**
   - **Cấp độ 1 (References):** trích xuất từ `.bib` theo luồng biên dịch (lược bỏ các mục không được trích dẫn trong thư viện `.bib` tổng), khối `\bibitem[opt]{key}` và mục References thủ công; gộp mục trùng theo `DOI` → `arXiv ID` → `Title + Author + Year`, **hợp nhất đầy đủ các trường (Field Unionization)** và đồng bộ lại toàn bộ lệnh `\cite{}` theo `key_map` từng phiên bản.
   - **Cấp độ 2 (Full-text & Merkle Subtree):** thực hiện **sau khi đã làm sạch và đồng bộ `\cite{}`**; băm nội dung SHA-256 cho nút lá/đề mục và băm Merkle từ dưới lên cho `list`/`item` kèm chỉ số lặp `occ_idx` để vừa khử trùng lặp xuyên phiên bản `v1..vN`, vừa giữ nguyên các câu giống nhau xuất hiện ở nhiều vị trí trong cùng một phiên bản.

```{code-cell} python3
:tags: [hide-input]

import os
import sys
from pathlib import Path
from IPython.display import HTML, Markdown, display

project = next(
    (p for p in [Path.cwd(), *Path.cwd().parents] if (p / "src/ids_arxiv/parser/m2_report.py").is_file()),
    None,
)
if project is not None:
    sys.path.insert(0, str(project / "src"))

from ids_arxiv.parser.m2_report import (
    load_m2_snapshot,
    m2_benchmark_table,
    m2_coverage_table,
    m2_dedup_table,
    m2_elements_and_depth_figure,
)

default_snap = project / "artifacts/m2-report/snapshot.json" if project else Path("m2-report-snapshot.json")
snap_path = Path(os.environ.get("IDS_M2_REPORT_SNAPSHOT", str(default_snap)))
m2_snap = load_m2_snapshot(snap_path) if snap_path.is_file() else None

if m2_snap is None:
    display(
        Markdown(
            "**TRẠNG THÁI DỮ LIỆU M2:** Chưa nạp tệp `artifacts/m2-report/snapshot.json` từ đợt chạy Colab CPU. "
            "Báo cáo không hiển thị số liệu giả lập; toàn bộ bảng và biểu đồ dưới đây sẽ tự động kết xuất ngay khi nạp snapshot."
        )
    )
else:
    display(
        Markdown(
            f"**Snapshot M2:** `{m2_snap['generated_at']}` — Toàn bộ bảng và đồ thị dưới đây được sinh tự động khi biên dịch Jupyter Book."
        )
    )
```

---

## 2.2. Thống kê Độ phủ Phân tích & Hiệu quả Khử Trùng lặp 2 Cấp độ

```{code-cell} python3
:tags: [hide-input]

if m2_snap is not None:
    cov_df = m2_coverage_table(m2_snap, hide_student_id=True)
    display(Markdown("### Bảng 2.1 — Độ phủ phân tích cú pháp và trạng thái phiên bản"))
    display(HTML(cov_df.astype(object).where(cov_df.notna(), "N/A").to_html(index=False, border=0)))

    dedup_df = m2_dedup_table(m2_snap, hide_student_id=True)
    display(Markdown("### Bảng 2.2 — Thống kê trước và sau Khử trùng lặp 2 cấp độ (Full-text & BibTeX)"))
    display(HTML(dedup_df.astype(object).where(dedup_df.notna(), "N/A").to_html(index=False, border=0)))

    fig = m2_elements_and_depth_figure(m2_snap)
    display(fig)
    import matplotlib.pyplot as plt
    plt.close(fig)
```

---

## 2.3. Đánh giá Hiệu năng Thực nghiệm trên Google Colab CPU

```{code-cell} python3
:tags: [hide-input]

if m2_snap is not None:
    bench_df = m2_benchmark_table(m2_snap, hide_student_id=True)
    display(Markdown("### Bảng 2.3 — Thời gian thực thi, Peak RAM và Dung lượng lưu trữ đầu ra (Colab CPU)"))
    display(HTML(bench_df.astype(object).where(bench_df.notna(), "N/A").to_html(index=False, border=0)))
```
