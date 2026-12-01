# Tài liệu Bàn giao Milestone 2 → Milestone 3 (Nhóm 13)

Tài liệu này mô tả chính xác vị trí lưu trữ kết quả M2 trên Google Drive, định dạng đầu ra của 15.000 bài báo đã chuẩn hóa, cách giải nén siêu tốc trên Google Colab SSD (3 giây/5.000 bài) và giao thức kết nối trực tiếp sang **Milestone 3 (Reference Matching & 6-Table Hugging Face Parquet Export)**.

---

## 1. Vị trí Dữ liệu M1 & M2 trên Google Drive

Thư mục gốc chung: `/content/drive/MyDrive/IDS_Nhom13_Corpus_Backup`

Với từng thành viên `oid` $\in \{\text{`23120364`}, \text{`23120358`}, \text{`23120345`}\}$:

| Thành phần | Đường dẫn trên Google Drive | Ghi chú sử dụng ở M3 |
|:---|:---|:---|
| **Dữ liệu M1 (`metadata.json`, `references.json`)** | `m1-team-v4/<oid>/main/full/<oid>/raw/<dir_id>/` | Chứa `metadata.json` (bảng `papers`) và `references.json` (tập ứng viên S2 $n$ bài arXiv cho M3 & bảng `references`). |
| **Gói kết quả M2 nén chuẩn (`tar.gz`)** | `m1-team-v4/<oid>/main/m2-processed-<oid>.tar.gz` | ~215–225 MB/thành viên; chứa đủ 5.000 thư mục `<oid>/<dir_id>/`. **Luôn kéo file nén này về SSD `/tmp` giải nén (~3 giây)** thay vì đọc file lẻ qua Drive FUSE. |
| **Thống kê M2 cấp thành viên** | `m1-team-v4/<oid>/main/m2-owner-report-<oid>.json` | Tổng hợp độ phủ, tỉ lệ khử trùng lặp 2 cấp độ và benchmark Colab CPU. |
| **Snapshot báo cáo Chương 2 (15.000 bài)** | `m2-report-snapshot.json` *(chép về repo tại `artifacts/m2-report/snapshot.json`)* | Đầu vào duy nhất để Jupyter Book tự sinh bảng & biểu đồ Chương 2. |

---

## 2. Cấu trúc 4 File Đầu ra M2 trong mỗi Bài báo (`<dir_id>/`)

Khi giải nén `m2-processed-<oid>.tar.gz` ra `/tmp/m2/<oid>/<dir_id>/` (ví dụ `2509-01047/`), mỗi bài báo gồm đúng **4 file hợp đồng**:

### 2.1. `hierarchy.json` — Cây phân cấp & Toàn văn đã Khử trùng lặp Cấp độ 2
```json
{
  "elements": {
    "2509-01047#doc_a1b2c3d4e5f6": "Paper Title",
    "2509-01047#sec_112233445566": "Introduction",
    "2509-01047#sent_998877665544": "Recent advances in $L_2$ optimization \\cite{smith2023deep} improve convergence."
  },
  "hierarchy": {
    "1": {
      "2509-01047#sec_112233445566": "2509-01047#doc_a1b2c3d4e5f6",
      "2509-01047#sent_998877665544": "2509-01047#sec_112233445566"
    },
    "2": {}
  },
  "version_states": {
    "1": "parsed",
    "2": "pdf_only"
  },
  "element_kinds": {
    "2509-01047#doc_a1b2c3d4e5f6": "document",
    "2509-01047#sec_112233445566": "section",
    "2509-01047#sent_998877665544": "sentence"
  }
}
```
- `element_kinds` chỉ nhận tập giá trị chuẩn: `document`, `chapter`, `section`, `subsection`, `subsubsection`, `paragraph`, `list`, `item` (nút nội) và `sentence`, `formula`, `figure` (nút lá; mọi bảng `table` đã quy về `figure`).
- Mọi toán inline đã chuẩn hóa về `$...$`, toán khối về `\begin{equation}...\end{equation}`, lệnh `\cite{...}` đã đồng bộ sang `citation_key` chuẩn của `refs.bib`.

### 2.2. `bibtex_entries.json` & `refs.bib` — Đầu vào $m$ mục BibTeX cho M3
Thay vì phải parse lại `refs.bib` bằng regex ở M3, M2 đã xuất sẵn **`bibtex_entries.json`** (khớp 1–1 với `refs.bib` sau khi hợp nhất trường Field Unionization và khử trùng lặp Cấp độ 1):
```json
[
  {
    "citation_key": "smith2023deep",
    "entry_type": "article",
    "title": "Deep Optimization in Modern Networks",
    "authors": ["Alice Smith", "John Doe"],
    "year": 2023,
    "doi": "10.1000/xyz.123",
    "arxiv_id": "2305.12345",
    "journal": "NeurIPS",
    "url": "",
    "raw_text": ""
  }
]
```
> ⚠️ **Chống Data Leakage quan trọng ở M3:** Trường `arxiv_id` / `doi` trong `bibtex_entries.json` rất hữu ích để xây dựng bộ **Automatic Labelling ($\ge 10\%$ kho bài)** độ chính xác cao, nhưng khi đưa vào **Feature Matrix huấn luyện mô hình ML**, cần cân nhắc loại bỏ tính năng so khớp trực tiếp chuỗi `arxiv_id` thô nếu muốn mô hình học thực chất trên Title + Authors + Year + Hierarchy Context (hoặc trình bày rõ ablation study trên Poster).

### 2.3. `parse_status.json` — Trích xuất sẵn Đặc trưng Phân cấp (`citation_contexts`) cho M3!
M2 đã tính sẵn ngữ cảnh phân cấp cho từng `citation_key` ngay trong `parse_status.json["citation_contexts"]` (ưu tiên phiên bản `parsed` mới nhất):
```json
"citation_contexts": {
  "smith2023deep": {
    "frequency": 3,
    "first_depth": 2,
    "section_titles": ["Introduction", "Related Work"],
    "min_normalized_position": 0.0842
  }
}
```
Nhóm làm M3 có thể nạp trực tiếp 4 nhóm đặc trưng phân cấp cực mạnh từ đây mà không cần duyệt lại cây:
1. `cite_frequency`: Tổng số lần `citation_key` được gọi trong bài.
2. `first_tree_depth`: Độ sâu phân cấp nơi trích dẫn xuất hiện lần đầu.
3. `min_normalized_position` $\in [0, 1]$: Vị trí xuất hiện đầu tiên tính theo tỷ lệ phần tử lá từ đầu đến cuối bài.
4. `section_role_flags`: Kiểm tra từ khóa trên `section_titles` (`intro`, `related` / `background`, `method` / `approach`, `experiment` / `result`).

---

## 3. Đoạn Code Giải nén Siêu tốc trên Colab cho M3 (3 giây / 5.000 bài)

```python
import tarfile
from pathlib import Path

DRIVE = Path("/content/drive/MyDrive/IDS_Nhom13_Corpus_Backup")
SSD_M3 = Path("/tmp/ids13-m3-proc")
SSD_M3.mkdir(parents=True, exist_ok=True)

for oid in ("23120364", "23120358", "23120345"):
    tar_path = DRIVE / "m1-team-v4" / oid / "main" / f"m2-processed-{oid}.tar.gz"
    with tarfile.open(tar_path, "r:gz") as tar:
        tar.extractall(SSD_M3, filter="data")
    print(f"[OK] Đã bung {oid} ra {SSD_M3 / oid}")
```

---

## 4. Checklist Quy chuẩn Đề bài Milestone 3 & Xuất 6 Bảng Hugging Face Parquet

1. **Gán nhãn Ground Truth (`Data Labelling`):**
   - **Manual Labelling:** $\ge 5$ bài báo, tổng số cặp khớp đúng `(citation_key, ref_arxiv_id)` $\ge 20$ cặp.
   - **Automatic Labelling:** $\ge 10\%$ số bài báo còn lại bằng heuristic cổ điển (chuẩn hóa tiêu đề + trùng họ tác giả đầu + năm / mã arXiv trong `.bib`).
2. **Chia tập theo ĐƠN VỊ BÀI BÁO (`Publication-level Split` — tuyệt đối không chia ngẫu nhiên theo cặp):**
   - `test`: đúng **1 bài manual** + **1 bài auto**.
   - `valid`: đúng **1 bài manual** + **1 bài auto**.
   - `train`: toàn bộ các bài đã gán nhãn còn lại (manual + auto).
3. **Đánh giá & Bảng `predictions`:**
   - Với mỗi `citation_key` của bài có $n$ ứng viên trong `references.json`, xếp hạng giảm dần xác suất khớp để xuất Top-5 (`cand_1` .. `cand_5`) và tính **MRR** trên tập `test`.
   - Lưu file Parquet bảng `predictions` theo đúng schema `PREDICTIONS_ARROW_SCHEMA` (`arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id`, `cand_1`..`cand_5`) — **chỉ chứa các bài thuộc `train`, `valid`, `test`**.
4. **Đóng gói & Upload 6 Bảng Parquet Cá nhân lên Hugging Face (`scripts/publish_hf.py`):**
   Script `scripts/publish_hf.py` đã hỗ trợ **tự động bung `m2-processed-<student_id>.tar.gz` ra SSD** và kiểm định PyArrow cho cả 6 bảng (`papers`, `references`, `elements`, `hierarchy`, `bibtex`, `predictions`):
   ```bash
   python scripts/publish_hf.py \
     --mode dataset \
     --student-id 23120358 \
     --repo-id <hf_username>/ids-arxiv-23120358 \
     --drive-root /content/drive/MyDrive/IDS_Nhom13_Corpus_Backup \
     --predictions /tmp/predictions_all.parquet
   ```
   *(Mỗi thành viên chạy với `--student-id` và `HF_TOKEN` cá nhân của mình để nộp link Dataset riêng lên Moodle theo quy định).*
