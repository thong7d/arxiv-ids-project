# Đồ án nhập môn khoa học dữ liệu — Nhóm 13 (FIT - HCMUS)

Pipeline xử lý dữ liệu bài báo khoa học trên arXiv theo 3 giai đoạn: thu thập mã nguồn LaTeX và trích dẫn (Milestone 1), phân tích cây phân cấp và khử trùng lặp (Milestone 2), và mô hình học máy truyền thống ghép nối trích dẫn kết hợp xuất bản bộ dữ liệu Hugging Face (Milestone 3).

- **Trường/khoa:** Khoa Công nghệ Thông tin — Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM
- **Báo cáo Jupyter Book (M1 & M2):** https://thong7d.github.io/arxiv-ids-project/
- **Kho mã nguồn chung:** https://github.com/thong7d/arxiv-ids-project

## 1. Thành viên và phân công dữ liệu

Tổng phạm vi thu thập của nhóm là **15.000 bài báo arXiv** trong giai đoạn tháng 08–09/2025 (5.000 ID không chồng lấn cho mỗi thành viên, khai báo tại [configs/members.csv](configs/members.csv)):

| Thành viên | MSSV | Dải arXiv ID phân công | Phụ trách chính | Hugging Face Dataset cá nhân |
|:---|:---:|:---|:---|:---|
| Phạm Minh Thông | `23120364` | `2508.17872` – `2509.01046` (5.000 ID) | Kiến trúc hệ thống, Milestone 1 (Crawling & Audit), CI/CD | [thong7d/ids-arxiv-23120364](https://huggingface.co/datasets/thong7d/ids-arxiv-23120364) |
| Nguyễn Tiến Thành | `23120358` | `2509.01047` – `2509.06046` (5.000 ID) | Milestone 2 (Hierarchical LaTeX Parsing & Deduplication) | [ntthanh0307/ids-arxiv-23120358](https://huggingface.co/datasets/ntthanh0307/ids-arxiv-23120358) |
| Nguyễn Trịnh Quang | `23120345` | `2509.06047` – `2509.11046` (5.000 ID) | Milestone 3 (ML Reference Matching & Hugging Face Export) | [quanghs1020/ids-arxiv-23120345](https://huggingface.co/datasets/quanghs1020/ids-arxiv-23120345) |

## 2. Kiến trúc tổng quan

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

## 3. Tóm tắt kết quả thực nghiệm (M1 & M2 trên 15.000 bài báo)

- **Milestone 1 (Data Crawling — [book/ch1_crawling.md](book/ch1_crawling.md)):**
  - Cả 3/3 dải đã kiểm toán độc lập và chốt vận hành (`operational_closed = True`, `pending = 0`).
  - Tổng hợp toàn nhóm: `14.888 / 15.000` `full_success` (`99.25%`), `101` `verified_exception` (rút bài HTTP 404 có bằng chứng), `11` `references_unavailable` (Semantic Scholar HTTP 404).
  - Lọc ảnh nhị phân trên cohort `13.621` bài: giảm từ trung bình `6.96 MB` xuống `391.6 KB` TeX/Bib (`-94.51%`, tổng `5.19 GiB`).
- **Milestone 2 (Hierarchical Parsing — [book/ch2_parsing.md](book/ch2_parsing.md)):**
  - Đã phân tích `15.000 / 15.000` bài báo (`13.773` bài có mã nguồn LaTeX với `21.741` phiên bản TeX đạt tỷ lệ thành công `100.00%`, `0` lỗi schema; các phiên bản `pdf_only` và `not_found_404` được giữ nguyên dưới dạng cây rỗng).
  - Khử trùng lặp Cấp 2 (Full-text): giảm từ `10.061.522` xuống `6.911.117` phần tử (`-31.31%` toàn tập).
  - Khử trùng lặp Cấp 1 (BibTeX): bóc tách 3 tầng (`.bib`, `\bibitem`, và `1.496` mục References viết tay); giảm từ `864.558` xuống `563.404` mục BibTeX chuẩn (`-34.83%`), đồng bộ `24.558` lệnh `\cite{}`.
  - Hiệu năng Colab CPU: tổng thời gian thực thi `72.3 phút` (`~0.289 giây/bài`), Peak RAM tối đa `1.94 GB`.

## 4. Báo cáo Milestone 3 — Pipeline ML ghép nối trích dẫn

Toàn bộ kết quả và phân tích Milestone 3 được huấn luyện **100% offline trên Google Colab CPU** (`scikit-learn`, `scipy`, `rapidfuzz`, `random_state = 42`), **không sử dụng LLM hay mô hình pretrained**.

### 4.1. Tiền xử lý & không gian ứng viên (`src/ids_arxiv/matching/cleaning.py`, `data_loader.py`)
- **Không gian ứng viên:** Với mỗi bài báo có $m$ mục BibTeX chuẩn hóa từ M2 và $n$ trích dẫn có arXiv ID từ Semantic Scholar ở M1, hệ thống tạo không gian đầy đủ $m \times n$ cặp `(citation_key, ref_arxiv_id)` để xếp hạng Top-5 (`cand_1`..`cand_5`, điền `null` khi $n < 5$).
- **Làm sạch chuỗi:** Gỡ lệnh và dấu LaTeX (`\"o`, `\textbf{...}`, `{}`), chuẩn hóa Unicode NFKD, chuyển chữ thường, loại bỏ stop-words học thuật, tách họ tác giả (hỗ trợ cả `"Last, First"` và `"First Last"`), chuẩn hóa DOI (bỏ tiền tố URL) và arXiv ID (bỏ hậu tố `vN`, giữ nguyên mã cũ như `hep-th/9901001`).

### 4.2. Xây dựng Ground Truth & định dạng nhãn (`src/ids_arxiv/matching/labeling.py`)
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

### 4.3. Chiến lược chia tập chống rò rỉ (Publication-level Split, `random_state = 42`)
Toàn bộ 1.515 bài báo của 3 thành viên được gộp pool chung và chia ở **cấp độ bài báo** (0% chồng lấn `arxiv_id` giữa các tập; `TfidfVectorizer` và `StandardScaler` chỉ `fit` duy nhất trên tập Train):

| Partition | Số bài báo | Cơ cấu đóng góp (3 thành viên) | Tổng BibTeX entries | Tổng số cặp $m \times n$ |
|:---|---:|:---|---:|---:|
| **`train`** | **1.503** | 9 manual + 1.494 auto (501 bài/người) | 77.821 | **2.149.504** |
| **`valid`** | **6** | 3 manual + 3 auto (mỗi người 1 manual + 1 auto) | 307 | **7.234** |
| **`test`** | **6** | 3 manual + 3 auto (mỗi người 1 manual + 1 auto) | 274 | **7.401** |
| **Tổng** | **1.515** | **505 bài / thành viên** | **78.402** | **2.164.139** |

### 4.4. Trích xuất đặc trưng — 31 Features thuộc 5 nhóm (`src/ids_arxiv/matching/features.py`)

| Nhóm đặc trưng | Số lượng | Danh sách đặc trưng | Biện giải khoa học (Justification) |
|:---|---:|:---|:---|
| **1. Title Similarity** | 9 | `title_levenshtein`, `title_jaro_winkler`, `title_token_jaccard`, `title_token_set_ratio`, `title_word_tfidf_cos`, `title_char_tfidf_cos`, `title_len_ratio`, `title_exact_match`, `title_missing_flag` | Tín hiệu cốt lõi nhất; kết hợp edit-distance (bắt lỗi gõ/dấu câu), token-set (bắt đổi thứ tự/tiền tố) và word/char 3–4 gram TF-IDF cosine (fit trên Train) để bền vững trước dị bản tiêu đề hội nghị vs arXiv. |
| **2. Author Overlap** | 6 | `author_first_exact`, `author_first_sim`, `author_surname_jaccard`, `author_overlap_ratio`, `author_count_diff`, `author_missing_flag` | Phân biệt các bài cùng chủ đề có tiêu đề gần giống nhau (ví dụ hai bài survey cùng từ khóa) thông qua họ tác giả đầu và tỷ lệ trùng tập họ tác giả. |
| **3. Temporal** | 5 | `year_exact`, `year_abs_diff`, `year_diff_le_1`, `year_signed_diff`, `year_missing_flag` | Bản xuất bản hội nghị thường trễ 0–2 năm so với bản preprint arXiv; `year_diff_le_1` và `year_abs_diff` giúp lọc nhiễu các bài cách nhau nhiều năm. |
| **4. Identifier** | 3 | `doi_exact`, `arxiv_id_exact`, `has_identifier_flag` | Định danh duy nhất có độ chính xác gần như tuyệt đối khi tác giả ghi DOI hoặc arXiv ID trong `.bib`, giải quyết các trường hợp tiêu đề bị rút gọn hoặc dính ký hiệu toán học. |
| **5. Document Hierarchy (M2)** | 8 | `hier_frequency`, `hier_first_depth`, `hier_min_norm_pos`, `hier_in_intro`, `hier_in_related`, `hier_in_method`, `hier_in_exp`, `hier_missing_flag` | Khai thác trực tiếp `parse_status.json["citation_contexts"]` từ M2; phản ánh mức độ trung tâm và vị trí ngữ cảnh trích dẫn trong bài báo (giúp phân biệt bài nền tảng thường có trên arXiv với tài liệu tham khảo phụ). |

### 4.5. Kết quả huấn luyện & đánh giá MRR@5 (`src/ids_arxiv/matching/models.py`, `evaluation.py`)

| Mô hình | Official Test MRR@5 *(trên $\|Q\|=123$ cặp match)* | All-Entry Valid MRR@5 *(gồm `null`=0)* | All-Entry Test MRR@5 *(gồm `null`=0)* | Test Recall@1 *(all-entry)* | Test Recall@5 *(all-entry)* |
|:---|---:|---:|---:|---:|---:|
| `heuristic_exact` *(locked best)* | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `weighted_similarity` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `logistic_regression` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `random_forest` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |
| `hist_gradient_boosting` | **1.0000** | 0.4007 | 0.4489 | 0.4489 | 0.4489 |

**Phân rã chi tiết trên tập Test (`274` entries = `123` cặp có arXiv match + `151` entries `null`):**
- **Official MRR@5 (chỉ tính trên $|Q| = 123$ cặp có đối ứng hợp lệ):** **`1.0000`** (`123/123` đúng ngay vị trí Top-1 `cand_1`).
- **All-Entry MRR@5 (tính cả 151 mục `null` = 0 vào mẫu số):** **`0.4489`** (95% Bootstrap CI: `[0.3942, 0.5109]`, đúng bằng trần lý thuyết `positive_coverage = 123/274 = 44.89%`):
  - **Manual Test (121 entries):** Official MRR@5 = **`1.0000`** (`60/60`) · All-entry = `0.4959`
  - **Auto Test (153 entries):** Official MRR@5 = **`1.0000`** (`63/63`) · All-entry = `0.4118`
  - **Theo từng thành viên:** `23120364` (`51` match, All-entry `0.5426`), `23120345` (`52` match, All-entry `0.4602`), `23120358` (`20` match, All-entry `0.2985`) — cả 3 dải đều đạt Official MRR@5 = **`1.0000`**.

### 4.6. Feature Ablation & Error Analysis

| Cấu hình Ablation | Số features | All-Entry Valid MRR@5 | All-Entry Test MRR@5 | Test Recall@1 | Test Recall@5 |
|:---|---:|---:|---:|---:|---:|
| `title_only` | 9 | 0.3803 | 0.4471 | 0.4453 | 0.4489 |
| `title_author_year` | 20 | 0.3803 | 0.4471 | 0.4453 | 0.4489 |
| `all_without_hierarchy` | 23 | **0.4007** | **0.4489** | **0.4489** | **0.4489** |
| `all_features` | 31 | **0.4007** | **0.4489** | **0.4489** | **0.4489** |

- **Phân tích Ablation:** Chỉ dùng `title_only` bỏ lỡ một số ca có công thức toán / biến thể tiêu đề (Valid = `0.3803`, Test Recall@1 = `0.4453`). Khi bổ sung nhóm **Identifier (`doi_exact`, `arxiv_id_exact`)**, Valid MRR@5 tăng **+0.0204** lên `0.4007` và Test chạm trần tuyệt đối `123/123` ở Top-1.
- **Phân tích lỗi (`error_analysis.csv` — 50 dòng phân tích trên tập Test):** `100%` (`50/50`) các ca có `reciprocal_rank = 0` thuộc nhóm `no_arxiv_groundtruth` (sách giáo khoa, báo cáo kỹ thuật, bài hội nghị không tồn tại trong `references.json` arXiv-only như `openai2023gpt4`, `claude`, `Hall` — *Lie groups...*).

## 5. Cấu trúc 6 bảng Hugging Face Dataset (Sharded Parquet ZSTD)

Mỗi thành viên tự xuất và lưu trữ dataset cá nhân trên Hugging Face gồm đúng **6 bảng chuẩn** theo [docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md](docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md) (không có bảng `sources`):

- **Phạm Minh Thông (`23120364`):** https://huggingface.co/datasets/thong7d/ids-arxiv-23120364
- **Nguyễn Tiến Thành (`23120358`):** https://huggingface.co/datasets/ntthanh0307/ids-arxiv-23120358
- **Nguyễn Trịnh Quang (`23120345`):** https://huggingface.co/datasets/quanghs1020/ids-arxiv-23120345

| Bảng (`config_name`) | Tổng số dòng (3 thành viên) | Khóa chính / Liên kết | Mô tả |
|:---|---:|:---|:---|
| `papers` | `15.000` | `arxiv_id` | Siêu dữ liệu bài báo (M1) thuộc đúng dải 5.000 ID cá nhân |
| `references` | `278.309` | `arxiv_id + ref_arxiv_id` | Trích dẫn có arXiv ID từ Semantic Scholar API (M1) |
| `elements` | `6.911.117` | `element_id`, `arxiv_id` | Các nút văn bản/toán/hình đã chuẩn hóa & khử trùng lặp xuyên phiên bản (M2) |
| `hierarchy` | `10.039.781` | `arxiv_id + version + element_id + parent_id` | Quan hệ cây phân cấp theo từng phiên bản (M2) |
| `bibtex` | `563.404` | `arxiv_id + citation_key` | Các mục BibTeX đã hợp nhất trường & khử trùng lặp (M2) |
| `predictions` | `78.402` | `arxiv_id + citation_key` | Kết quả xếp hạng Top-5 (`cand_1`..`cand_5`) và `partition` (`train`/`valid`/`test`) cho 505 bài tham gia M3 thuộc dải cá nhân |

## 6. Cài đặt môi trường & sử dụng CLI (`ids-arxiv`)

Yêu cầu: Python `>= 3.11` và Git.

```powershell
# Tạo môi trường ảo (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

Hoặc sử dụng `uv`:

```powershell
uv venv --python 3.11 .venv
.\.venv\Scripts\activate
uv pip install -r requirements.txt
uv pip install -e .
```

Sao chép `.env.example` thành `.env` và điền thông tin cá nhân (`ARXIV_CONTACT_EMAIL`, `SEMANTIC_SCHOLAR_API_KEY`, `HF_TOKEN`). Toàn bộ các giai đoạn đều gọi trực tiếp qua `python -m ids_arxiv`:

```powershell
# 1. Khám phá và tạo manifest 15.000 ID
python -m ids_arxiv discover --config configs/members.csv

# 2. Thu thập dữ liệu thô (Milestone 1)
python -m ids_arxiv crawl --manifest data/manifests/papers.parquet --resume

# 3. Phân tích phân cấp và chuẩn hóa LaTeX (Milestone 2)
python -m ids_arxiv parse --input data/raw --output data/processed --student-id 23120364 --resume

# 4. Xuất mẫu gán nhãn thủ công và tạo tập nhãn/chia tập (Milestone 3)
python -m ids_arxiv label --mode export-manual --raw-dir data/raw --input data/processed --output data/m3/manual --student-id 23120364
python -m ids_arxiv label --mode build-dataset --raw-dir data/raw --input data/processed --manual-file data/m3/manual/manual_labels_23120364.xlsx --output data/m3/labels --strict-manual

# 5. Huấn luyện mô hình, đánh giá MRR@5 và xuất predictions (Milestone 3)
python -m ids_arxiv train --config configs/model.yaml --raw-dir data/raw --processed-dir data/processed --labels data/m3/labels/entry_labels.parquet --output data/m3/models

# 6. Kiểm định dữ liệu từng giai đoạn
python -m ids_arxiv validate --stage raw --path data/raw
python -m ids_arxiv validate --stage processed --path data/processed
python -m ids_arxiv validate --stage hf --path exports/23120364 --student-id 23120364

# 7. Xuất 6 bảng Sharded Parquet chuẩn Hugging Face theo MSSV
python -m ids_arxiv export --student-id 23120364 --raw-dir data/raw --processed-dir data/processed --predictions data/m3/models/predictions_23120364.parquet --output exports
```

## 7. Chạy trên Google Colab CPU, kiểm thử & biên dịch báo cáo

- **Milestone 1:** [notebooks/IDS13_M1_Colab.ipynb](notebooks/IDS13_M1_Colab.ipynb) ([docs/M1_ONE_OWNER_WORKFLOW.md](docs/M1_ONE_OWNER_WORKFLOW.md)).
- **Milestone 2:** [scripts/colab_m2.py](scripts/colab_m2.py) ([docs/M2_TO_M3_HANDOFF.md](docs/M2_TO_M3_HANDOFF.md)).
- **Milestone 3 & Hugging Face Upload:** [notebooks/IDS13_M3_Colab.ipynb](notebooks/IDS13_M3_Colab.ipynb) ([docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md)).

```powershell
# Kiểm tra quy chuẩn mã nguồn & chạy bộ kiểm thử tự động
ruff check src tests scripts
pytest -v

# Biên dịch Jupyter Book cục bộ
pip install -r requirements-book.txt
jupyter-book build book --all --warningiserror --keep-going
```

## 8. Cấu trúc thư mục & tài liệu dự án

- [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) — Tổng quan yêu cầu đồ án và các hạng mục nộp bài.
- [docs/MILESTONE_1_CRAWLING.md](docs/MILESTONE_1_CRAWLING.md) — Đặc tả kỹ thuật Milestone 1.
- [docs/MILESTONE_2_PARSING.md](docs/MILESTONE_2_PARSING.md) — Đặc tả kỹ thuật Milestone 2.
- [docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md](docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md) — Đặc tả kỹ thuật Milestone 3, schema 6 bảng Parquet và Poster A2.
- [docs/M2_TO_M3_HANDOFF.md](docs/M2_TO_M3_HANDOFF.md) — Đặc tả bàn giao đầu ra M2 sang M3.
- [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md) — Hướng dẫn chạy M3 gộp 3 thành viên trên Colab CPU.
- [PLAN.md](PLAN.md) — Kế hoạch triển khai chi tiết của Nhóm 13.
