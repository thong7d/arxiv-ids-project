# Đồ án Nhập môn Khoa học Dữ liệu — Nhóm 13 (FIT-HCMUS)

**Chủ đề:** *arXiv End-to-End Data Science Pipeline* — Thu thập mã nguồn LaTeX (M1), Phân tích cú pháp phân cấp & Khử trùng lặp 2 cấp độ (M2), và Pipeline Machine Learning Ghép nối Trích dẫn (M3).

- **Thành viên & Dải arXiv ID được phân công (`15.000` bài báo):**

| Thành viên | MSSV | Dải arXiv ID | Số lượng |
|:---|---:|:---|---:|
| Phạm Minh Thông | `23120364` | `2508.17872` → `2509.01046` | 5.000 |
| Nguyễn Tiến Thành | `23120358` | `2509.01047` → `2509.06046` | 5.000 |
| Nguyễn Trịnh Quang | `23120345` | `2509.06047` → `2509.11046` | 5.000 |

- **Kho mã nguồn chung:** https://github.com/thong7d/arxiv-ids-project
- **Báo cáo Jupyter Book (M1 & M2):** https://thong7d.github.io/arxiv-ids-project/

---

## 1. Tổng quan Kiến trúc Pipeline

```text
configs/members.csv (15.000 arXiv IDs, không chồng lấn)
  ├── [M1] Crawl đa phiên bản (v1..vN) từ export.arxiv.org + lọc chỉ giữ .tex/.bib
  │        + Metadata & References từ Semantic Scholar API -> raw/<paper_id>/
  ├── [M2] Phân tích cây phân cấp LaTeX + Chuẩn hóa toán học ($...$, \begin{equation})
  │        + Khử trùng lặp 2 cấp độ (BibTeX Field Union + Full-text Dedup)
  │        -> processed/<paper_id>/{hierarchy.json, refs.bib, bibtex_entries.json, parse_status.json}
  ├── [M3] Pipeline ML truyền thống trên CPU (Clean -> Manual & Auto Label -> Publication Split
  │        -> 31 Features (5 nhóm) -> 5 Mô hình -> Top-5 Ranking & MRR@5 -> Ablation & Error Analysis)
  │        -> predictions_<MSSV>.parquet
  └── [Export] Xuất 6 bảng Sharded Parquet (ZSTD) theo từng MSSV -> Hugging Face Dataset cá nhân
```

---

## 2. Cài đặt Môi trường (Windows & Linux / Google Colab CPU)

### Yêu cầu
- Python `>= 3.11` (khuyên dùng `uv`).
- Git đã cài đặt.

### Thiết lập môi trường local
```powershell
# Cách 1: Dùng uv (nhanh nhất)
uv venv --python 3.11 .venv
.\.venv\Scripts\activate
uv pip install -r requirements.txt
uv pip install -e .

# Cách 2: Dùng python venv tiêu chuẩn
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

### Biến môi trường (`.env` hoặc Colab Secrets)
Copy `.env.example` thành `.env` (không commit `.env` lên Git):
- `ARXIV_CONTACT_EMAIL`: Email liên hệ trong `User-Agent` (dùng cho M1).
- `SEMANTIC_SCHOLAR_API_KEY`: API key cá nhân Semantic Scholar (dùng cho M1).
- `HF_TOKEN`: Hugging Face **Write token** cá nhân (chỉ cần khi upload dataset lên Hugging Face).

> **Lưu ý:** Toàn bộ Milestone 2 và Milestone 3 chạy **100% offline trên Google Colab CPU**, không gọi LLM hay bất kỳ API bên ngoài nào.

---

## 3. Hướng dẫn Chạy Pipeline qua CLI (`ids-arxiv`)

```powershell
# 1. Khám phá dải ID & sinh manifest không chồng lấn
python -m ids_arxiv discover --config configs/members.csv

# 2. [M1] Thu thập mã nguồn LaTeX & metadata/references
python -m ids_arxiv crawl --manifest data/manifests/papers.parquet --resume

# 3. [M2] Phân tích cây phân cấp, chuẩn hóa toán học & khử trùng lặp 2 cấp độ
python -m ids_arxiv parse --input data/raw --output data/processed --resume

# 4a. [M3] Xuất 6 bài mẫu gán nhãn thủ công (CSV + Excel) cho từng thành viên
python -m ids_arxiv label --mode export-manual --raw-dir data/raw --input data/processed --output data/m3/manual --student-id 23120364

# 4b. [M3] Nạp nhãn thủ công + Gán nhãn tự động (>=10%) + Chia tập chống leakage
python -m ids_arxiv label --mode build-dataset --raw-dir data/raw --input data/processed \
  --manual-file manual_labels_23120364.xlsx --manual-file manual_labels_23120358.xlsx --manual-file manual_labels_23120345.xlsx \
  --output data/m3/labels --strict-manual

# 5. [M3] Trích xuất đặc trưng (fit trên Train), huấn luyện 5 mô hình, tính MRR@5, Ablation & Error Analysis
python -m ids_arxiv train --config configs/model.yaml --raw-dir data/raw --processed-dir data/processed \
  --labels data/m3/labels/entry_labels.parquet --output data/m3/models

# 6. Kiểm định dữ liệu qua các giai đoạn
python -m ids_arxiv validate --stage raw --path data/raw
python -m ids_arxiv validate --stage processed --path data/processed
python -m ids_arxiv validate --stage hf --path exports/23120364 --student-id 23120364

# 7. Xuất 6 bảng Sharded Parquet & upload lên Hugging Face cá nhân
python scripts/publish_hf.py --mode dataset --student-id 23120364 --repo-id <hf_username>/ids-arxiv-23120364 \
  --drive-root /content/drive/MyDrive/IDS_Nhom13_Corpus_Backup --predictions data/m3/models/predictions_23120364.parquet
```

Notebook vận hành trọn vẹn M3 trên Google Colab CPU: [notebooks/IDS13_M3_Colab.ipynb](notebooks/IDS13_M3_Colab.ipynb) và hướng dẫn chi tiết [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md).

---

## 4. Báo cáo Kỹ thuật Milestone 3 — Reference Matching Pipeline

*(Theo hướng dẫn Q&A Câu 10, toàn bộ phần thiết kế nhãn, biện giải đặc trưng, kết quả mô hình, Feature Ablation và Error Analysis của Milestone 3 được tài liệu hóa trực tiếp tại đây và tổng hợp trên Poster A2.)*

### 4.1. Phát biểu bài toán & Làm sạch dữ liệu (`src/ids_arxiv/matching/cleaning.py`)
- Với mỗi bài báo có $m$ mục BibTeX (từ M2 `bibtex_entries.json` / `refs.bib`) và $n$ bài arXiv tham khảo (từ M1 `references.json`), bài toán sinh toàn bộ không gian ứng viên $m \times n$ cặp `(arxiv_id, citation_key, ref_arxiv_id)`.
- Mỗi cặp được gán điểm xác suất khớp $p \in [0, 1]$, sau đó xếp hạng giảm dần trên toàn bộ $n$ ứng viên của từng `citation_key` (tie-break tất định tăng dần theo `ref_arxiv_id`) để xuất **Top-5 ứng viên** (`cand_1`..`cand_5`; pad `null` khi $n < 5$).
- **Làm sạch chuỗi:** Gỡ lệnh và dấu LaTeX (`\"o`, `\textbf{...}`, `{}`), chuẩn hóa Unicode NFKD, chuyển chữ thường, loại bỏ stop-words học thuật, tách họ tác giả (hỗ trợ cả `"Last, First"` và `"First Last"`), chuẩn hóa DOI (bỏ tiền tố URL) và arXiv ID (bỏ hậu tố `vN`, giữ nguyên mã cũ như `hep-th/9901001`).

### 4.2. Xây dựng Ground Truth & Định dạng Nhãn (`src/ids_arxiv/matching/labeling.py`)
Nhãn trung gian lưu tại `entry_labels.parquet` với các cột: `arxiv_id`, `owner_student_id`, `citation_key`, `groundtruth_arxiv_id` (nullable), `label_source` (`manual`/`auto`), `match_rule`, `partition` (`train`/`valid`/`test`).

1. **Gán nhãn thủ công (Manual Labeling):**
   - Mỗi thành viên tự gán nhãn **5 bài báo** ($\ge 20$ BibTeX entries/bài), đối chiếu trực tiếp với danh sách `references.json` (`reference_catalog`), gồm cả các ca biến thể tiêu đề / công thức toán LaTeX.
   - **Tổng kết cả nhóm:** **15 bài báo / 661 entries** (**357 cặp khớp dương tính** + 304 mục `null` không có bản arXiv trong `references.json`):
     - `23120364` (Thông): 5 bài, 201 entries (**93** khớp arXiv, 108 `null`)
     - `23120358` (Thành): 5 bài, 201 entries (**78** khớp arXiv, 123 `null`)
     - `23120345` (Quang): 5 bài, 259 entries (**186** khớp arXiv, 73 `null`)
2. **Gán nhãn tự động (Automatic Labeling):**
   - Áp dụng trên tập bài báo không trùng với tập Manual bằng 4 luật high-precision định trước (không dùng ML model để tự gán nhãn, tránh circular evaluation):
     1. `doi_exact`: Trùng DOI sau chuẩn hóa.
     2. `arxiv_id_exact`: Trùng arXiv ID trích từ `arxiv_id`/`eprint`/`url`.
     3. `title_exact`: Trùng khớp hoàn toàn tiêu đề sau chuẩn hóa (độ dài $\ge 12$ ký tự, $|\Delta\text{year}| \le 2$ nếu có).
     4. `title95_author_year`: `fuzz.ratio >= 0.95` + trùng họ tác giả đầu tiên + $|\Delta\text{year}| \le 1$.
   - Loại bỏ bài có cặp cạnh tranh mơ hồ (chỉ 2 bài bị loại trên toàn bộ pool) để bảo đảm mỗi bài được chọn có đủ 100% $m$ entries gán nhãn nhất quán.
   - **Tổng kết cả nhóm:** **1.500 bài auto** (**500 bài/thành viên** = 10% trên 4.995 bài còn lại mỗi người), gồm **26.069 cặp khớp dương tính** (`doi_exact`: 9.481, `title_exact`: 10.549, `arxiv_id_exact`: 5.849, `title95_author_year`: 190) và 51.672 mục `null`.

### 4.3. Chiến lược Chia tập Chống Rò rỉ (Publication-level Split, `random_state = 42`)
Toàn bộ 1.515 bài báo của 3 thành viên được gộp pool chung và chia ở **cấp độ bài báo** (0% chồng lấn `arxiv_id` giữa các tập; `TfidfVectorizer` và `StandardScaler` chỉ `fit` duy nhất trên tập Train):

| Partition | Số bài báo | Cơ cấu đóng góp (3 thành viên) | Tổng BibTeX entries | Tổng số cặp $m \times n$ |
|:---|---:|:---|---:|---:|
| **`train`** | **1.503** | 9 manual + 1.494 auto (501 bài/người) | 77.821 | **2.149.504** |
| **`valid`** | **6** | 3 manual + 3 auto (mỗi người 1 manual + 1 auto) | 307 | **7.234** |
| **`test`** | **6** | 3 manual + 3 auto (mỗi người 1 manual + 1 auto) | 274 | **7.401** |
| **Tổng** | **1.515** | **505 bài / thành viên** | **78.402** | **2.164.139** |

### 4.4. Trích xuất Đặc trưng — 31 Features thuộc 5 Nhóm (`src/ids_arxiv/matching/features.py`)

| Nhóm đặc trưng | Số lượng | Danh sách đặc trưng | Biện giải khoa học (Justification) |
|:---|---:|:---|:---|
| **1. Title Similarity** | 9 | `title_levenshtein`, `title_jaro_winkler`, `title_token_jaccard`, `title_token_set_ratio`, `title_word_tfidf_cos`, `title_char_tfidf_cos`, `title_len_ratio`, `title_exact_match`, `title_missing_flag` | Tín hiệu cốt lõi nhất; kết hợp edit-distance (bắt lỗi gõ/dấu câu), token-set (bắt đổi thứ tự/tiền tố) và word/char 3–4 gram TF-IDF cosine (fit trên Train) để bền vững trước dị bản tiêu đề hội nghị vs arXiv. |
| **2. Author Overlap** | 6 | `author_first_exact`, `author_first_sim`, `author_surname_jaccard`, `author_overlap_ratio`, `author_count_diff`, `author_missing_flag` | Phân biệt các bài cùng chủ đề có tiêu đề gần giống nhau (ví dụ hai bài survey cùng từ khóa) thông qua họ tác giả đầu và tỷ lệ trùng tập họ tác giả. |
| **3. Temporal** | 5 | `year_exact`, `year_abs_diff`, `year_diff_le_1`, `year_signed_diff`, `year_missing_flag` | Bản xuất bản hội nghị thường trễ 0–2 năm so với bản preprint arXiv; `year_diff_le_1` và `year_abs_diff` giúp lọc nhiễu các bài cách nhau nhiều năm. |
| **4. Identifier** | 3 | `doi_exact`, `arxiv_id_exact`, `has_identifier_flag` | Định danh duy nhất có độ chính xác gần như tuyệt đối khi tác giả ghi DOI hoặc arXiv ID trong `.bib`, giải quyết các trường hợp tiêu đề bị rút gọn hoặc dính ký hiệu toán học. |
| **5. Document Hierarchy (M2)** | 8 | `hier_frequency`, `hier_first_depth`, `hier_min_norm_pos`, `hier_in_intro`, `hier_in_related`, `hier_in_method`, `hier_in_exp`, `hier_missing_flag` | Khai thác trực tiếp `parse_status.json["citation_contexts"]` từ M2; phản ánh mức độ trung tâm và vị trí ngữ cảnh trích dẫn trong bài báo (giúp phân biệt bài nền tảng thường có trên arXiv với tài liệu tham khảo phụ). |

### 4.5. Kết quả Huấn luyện & Đánh giá MRR@5 (`src/ids_arxiv/matching/models.py`, `evaluation.py`)

Tất cả 5 mô hình đều chạy **100% trên Google Colab CPU** (`random_state = 42`, không dùng pretrained model / LLM):

| Mô hình | Official Test MRR@5 *(trên $\|Q\|=123$ cặp match — Q&A 4.2)* | All-Entry Valid MRR@5 *(gồm `null`=0)* | All-Entry Test MRR@5 *(gồm `null`=0)* | Test Recall@1 *(all-entry)* | Test Recall@5 *(all-entry)* |
|:---|---:|---:|---:|---:|---:|
| `heuristic_exact` *(locked best)* | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `weighted_similarity` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `logistic_regression` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `random_forest` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `hist_gradient_boosting` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |

**Phân rã chi tiết trên tập Test (`274` entries = `123` cặp có arXiv match + `151` entries `null`):**
- **Official MRR@5 (theo Q&A Câu 4 ý 2 — chỉ tính trên $|Q| = 123$ cặp có đối ứng hợp lệ):** **`1.0000`** (123/123 đúng ngay vị trí Top-1 `cand_1`).
- **All-Entry MRR@5 (tính cả 151 mục `null` = 0 vào mẫu số):** **`0.4489`** (95% Bootstrap CI: `[0.3942, 0.5109]`, đúng bằng trần lý thuyết `positive_coverage = 123/274 = 44.89%`):
  - **Manual Test (121 entries):** Official MRR@5 = **`1.0000`** (`60/60`) · All-entry = `0.4959`
  - **Auto Test (153 entries):** Official MRR@5 = **`1.0000`** (`63/63`) · All-entry = `0.4118`
  - **Theo từng thành viên:**
    - `23120364` (94 entries, 51 match): Official MRR@5 = **`1.0000`** · All-entry = `0.5426`
    - `23120345` (113 entries, 52 match): Official MRR@5 = **`1.0000`** · All-entry = `0.4602`
    - `23120358` (67 entries, 20 match): Official MRR@5 = **`1.0000`** · All-entry = `0.2985`

### 4.6. Feature Ablation & Error Analysis

| Cấu hình Ablation | Số features | All-Entry Valid MRR@5 | All-Entry Test MRR@5 | Test Recall@1 | Test Recall@5 |
|:---|---:|---:|---:|---:|---:|
| `title_only` | 9 | 0.3803 | 0.4471 | 0.4453 | 0.4489 |
| `title_author_year` | 20 | 0.3803 | 0.4471 | 0.4453 | 0.4489 |
| `all_without_hierarchy` | 23 | **0.4007** | **0.4489** | **0.4489** | **0.4489** |
| `all_features` | 31 | **0.4007** | **0.4489** | **0.4489** | **0.4489** |

- **Phân tích Ablation:** Chỉ dùng `title_only` bỏ lỡ một số ca có công thức toán / biến thể tiêu đề (Valid = `0.3803`, Test Recall@1 = `0.4453`). Khi bổ sung nhóm **Identifier (`doi_exact`, `arxiv_id_exact`)**, Valid MRR@5 tăng **+0.0204** lên `0.4007` và Test chạm trần tuyệt đối `123/123` ở Top-1. Nhóm đặc trưng **Hierarchy** mang thông tin ngữ cảnh cấp entry (bất biến giữa các ứng viên của cùng một entry) nên không làm thay đổi thứ hạng trong bài toán xếp hạng arXiv-only khi tiêu đề + định danh đã bão hòa, nhưng hữu ích để phát hiện bài nền tảng vs tài liệu phụ `null`.
- **Phân tích Lỗi (`error_analysis.csv` — 50 dòng phân tích trên tập Test):** 100% (50/50) các ca có `reciprocal_rank = 0` thuộc nhóm `no_arxiv_groundtruth` (sách giáo khoa, báo cáo kỹ thuật, bài hội nghị không tồn tại trong `references.json` arXiv-only như `openai2023gpt4`, `claude`, `Hall` — *Lie groups...*). Không có lỗi xếp sai nào trên các trích dẫn có bài arXiv hợp lệ.

---

## 5. Cấu trúc 6 Bảng Hugging Face Dataset (Sharded Parquet ZSTD)

Mỗi thành viên tự xuất và lưu trữ dataset cá nhân trên Hugging Face gồm đúng **6 bảng chuẩn** theo [SPEC_AUDIT_2026-11-13.md](docs/SPEC_AUDIT_2026-11-13.md) (không có bảng `sources`):

| Bảng (`config_name`) | Khóa chính / Liên kết | Mô tả |
|:---|:---|:---|
| `papers` | `arxiv_id` | Siêu dữ liệu bài báo (M1) thuộc đúng dải 5.000 ID cá nhân |
| `references` | `arxiv_id + ref_arxiv_id` | Trích dẫn có arXiv ID từ Semantic Scholar API (M1) |
| `elements` | `element_id`, `arxiv_id` | Các nút văn bản/toán/hình đã chuẩn hóa & khử trùng lặp xuyên phiên bản (M2) |
| `hierarchy` | `arxiv_id + version + element_id + parent_id` | Quan hệ cây phân cấp theo từng phiên bản (M2) |
| `bibtex` | `arxiv_id + citation_key` | Các mục BibTeX đã hợp nhất trường & khử trùng lặp (M2) |
| `predictions` | `arxiv_id + citation_key` | Kết quả xếp hạng Top-5 (`cand_1`..`cand_5`) và `partition` (`train`/`valid`/`test`) cho 505 bài tham gia M3 thuộc dải cá nhân |

---

## 6. Tài liệu Dự án

- [docs/SPEC_AUDIT_2026-11-13.md](docs/SPEC_AUDIT_2026-11-13.md) — Đối chiếu đặc tả chính thức 6 bảng Parquet & quy định M1/M2/M3.
- [docs/M2_TO_M3_HANDOFF.md](docs/M2_TO_M3_HANDOFF.md) — Đặc tả bàn giao đầu ra M2 sang M3.
- [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md) — Hướng dẫn vận hành M3 gộp 3 thành viên trên Google Colab CPU.
- [PLAN.md](PLAN.md) — Kế hoạch tổng thể 8 Phase của Nhóm 13.
