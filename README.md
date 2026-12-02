# Đồ án Nhập môn Khoa học Dữ liệu — Nhóm 13 (FIT - HCMUS)

Pipeline xử lý dữ liệu bài báo khoa học trên arXiv theo 3 giai đoạn: thu thập mã nguồn LaTeX và trích dẫn (Milestone 1), phân tích cây phân cấp và khử trùng lặp (Milestone 2), và mô hình học máy truyền thống ghép nối trích dẫn kết hợp xuất bản bộ dữ liệu Hugging Face (Milestone 3).

- **Trường/Khoa:** Khoa Công nghệ Thông tin — Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM
- **Báo cáo Jupyter Book (GitHub Pages):** https://thong7d.github.io/arxiv-ids-project/
- **Kho mã nguồn:** https://github.com/thong7d/arxiv-ids-project

## 1. Thành viên và phân công dữ liệu

Tổng phạm vi thu thập của nhóm là **15.000 bài báo arXiv** trong giai đoạn tháng 08–09/2025 (5.000 ID không chồng lấn cho mỗi thành viên, khai báo tại [configs/members.csv](configs/members.csv)):

| Thành viên | MSSV | Dải arXiv ID phân công | Phụ trách chính |
|:---|:---:|:---|:---|
| Phạm Minh Thông | `23120364` | `2508.17872` – `2509.01046` (5.000 ID) | Kiến trúc hệ thống, Milestone 1 (Crawling & Audit), CI/CD |
| Nguyễn Tiến Thành | `23120358` | `2509.01047` – `2509.06046` (5.000 ID) | Milestone 2 (Hierarchical LaTeX Parsing & Deduplication) |
| Nguyễn Trịnh Quang | `23120345` | `2509.06047` – `2509.11046` (5.000 ID) | Milestone 3 (ML Reference Matching & Hugging Face Export) |

## 2. Kiến trúc tổng quan

```text
arXiv Manifest (15.000 ID, đã xác minh qua OAI-PMH / Atom API)
  ├── Milestone 1: Thu thập toàn bộ phiên bản (v1..vN) từ export.arxiv.org/src/
  │     ├── Lọc bỏ tệp ảnh nhị phân, giữ nguyên .tex/.bib và mã hình trong LaTeX
  │     └── Thu thập metadata và trích dẫn từ Semantic Scholar API
  ├── Milestone 2: Phân tích cú pháp phân cấp & Chuẩn hóa (Colab CPU)
  │     ├── Xác định tệp TeX gốc, mở rộng đệ quy \input/\include/\subfile
  │     ├── Dựng cây phân cấp (hierarchy.json), chuẩn hóa toán học và tách câu
  │     └── Bóc tách BibTeX (refs.bib) và khử trùng lặp 2 cấp độ
  └── Milestone 3: Ghép nối trích dẫn bằng ML truyền thống (Colab CPU)
        ├── Gán nhãn thủ công (>= 5 bài/người) + gán nhãn tự động (>= 10% còn lại)
        ├── Trích xuất 5 nhóm đặc trưng (title, author, temporal, identifier, hierarchy)
        ├── Huấn luyện và so sánh 5 mô hình CPU theo MRR@5 (Top-5 candidates)
        └── Xuất 6 bảng Sharded Parquet chuẩn Hugging Face theo từng thành viên
```

## 3. Tóm tắt kết quả thực nghiệm (15.000 bài báo)

- **Milestone 1 (Data Crawling — [book/ch1_crawling.md](book/ch1_crawling.md)):**
  - Cả 3/3 dải đã kiểm toán độc lập và chốt vận hành (`operational_closed = True`, `pending = 0`).
  - Tổng hợp toàn nhóm: `14.888 / 15.000` `full_success` (`99.25%`), `101` `verified_exception` (rút bài HTTP 404 có bằng chứng), `11` `references_unavailable` (Semantic Scholar HTTP 404).
- **Milestone 2 (Hierarchical Parsing — [book/ch2_parsing.md](book/ch2_parsing.md)):**
  - Đã phân tích `15.000 / 15.000` bài báo (`13.773` bài có mã nguồn LaTeX với `21.741` phiên bản TeX đạt tỷ lệ thành công `100.00%`, `0` lỗi schema; các phiên bản `pdf_only` và `not_found_404` được giữ nguyên dưới dạng cây rỗng).
  - Khử trùng lặp Cấp 2 (Full-text): giảm từ `10.061.522` xuống `6.911.117` phần tử (`-31.31%` toàn tập).
  - Khử trùng lặp Cấp 1 (BibTeX): giảm từ `864.558` xuống `563.404` mục BibTeX chuẩn (`-34.83%`), đồng bộ `24.558` lệnh `\cite{}`.
  - Hiệu năng Colab CPU: tổng thời gian thực thi `72.3 phút` (`~0.289 giây/bài`), Peak RAM tối đa `1.94 GB`.
- **Milestone 3 (Reference Matching & Hugging Face — [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md)):**
  - Huấn luyện gộp trên CPU bằng `scikit-learn`, `scipy`, `rapidfuzz` (không sử dụng LLM hay mô hình pretrained), chống data leakage theo cấp bài báo (`random_state = 42`).
  - Xuất tự động `predictions_<MSSV>.parquet` và đóng gói **6 bảng Sharded Parquet** (`papers`, `references`, `elements`, `hierarchy`, `bibtex`, `predictions`) kèm Dataset Card `README.md` cho từng thành viên upload lên Hugging Face cá nhân.

## 4. Cài đặt môi trường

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

Sao chép `.env.example` thành `.env` và điền thông tin cá nhân khi chạy crawler hoặc đẩy dữ liệu lên Hugging Face:

```powershell
cp .env.example .env
```

- `ARXIV_CONTACT_EMAIL`: email liên hệ đính kèm trong `User-Agent` theo quy định arXiv API.
- `SEMANTIC_SCHOLAR_API_KEY`: API key Semantic Scholar (tùy chọn; hệ thống vẫn có rate limiter an toàn).
- `HF_TOKEN`: token ghi Hugging Face cá nhân (chỉ cần khi upload dataset).

## 5. Hướng dẫn sử dụng CLI (`ids-arxiv`)

Toàn bộ các giai đoạn đều có thể gọi trực tiếp qua `python -m ids_arxiv` hoặc lệnh `ids-arxiv`:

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

## 6. Chạy trên Google Colab CPU

- **Milestone 1:** mở [notebooks/IDS13_M1_Colab.ipynb](notebooks/IDS13_M1_Colab.ipynb) (hướng dẫn: [docs/M1_ONE_OWNER_WORKFLOW.md](docs/M1_ONE_OWNER_WORKFLOW.md)).
- **Milestone 2:** chạy [scripts/colab_m2.py](scripts/colab_m2.py) (hướng dẫn bàn giao: [docs/M2_TO_M3_HANDOFF.md](docs/M2_TO_M3_HANDOFF.md)).
- **Milestone 3 & Hugging Face Upload:** mở [notebooks/IDS13_M3_Colab.ipynb](notebooks/IDS13_M3_Colab.ipynb) (hướng dẫn 5 cell: [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md)).

## 7. Cấu trúc thư mục

```text
arxiv-ids-project/
├── book/                    # Nguồn Jupyter Book (intro.md, ch1_crawling.md, ch2_parsing.md)
├── configs/                 # Cấu hình phân công dải ID (members.csv) và tham số ML (model.yaml)
├── docs/                    # Đặc tả kỹ thuật và hướng dẫn vận hành M1, M2, M3
├── notebooks/               # Notebook vận hành trên Google Colab CPU (M1 và M3)
├── scripts/                 # Script vận hành Colab, audit, thu thập snapshot báo cáo và publish HF
├── src/ids_arxiv/
│   ├── crawler/             # Milestone 1: arXiv client, Semantic Scholar client, rate limiter
│   ├── parser/              # Milestone 2: compilation path, hierarchy builder, normalizer, deduplicator
│   ├── matching/            # Milestone 3: cleaning, labeling, features, models, evaluation, pipeline
│   ├── schemas/             # Pydantic & PyArrow schema (metadata, hierarchy, 6 bảng Parquet)
│   ├── cli.py               # Giao diện dòng lệnh hợp nhất
│   ├── exporter.py          # Đóng gói 6 bảng Sharded Parquet & Dataset Card
│   └── validator.py         # Kiểm định dữ liệu raw, processed và HF Parquet
├── tests/                   # Bộ kiểm thử tự động (pytest) và synthetic fixtures
├── PLAN.md                  # Kế hoạch triển khai chi tiết của nhóm
├── pyproject.toml           # Cấu hình package, pytest và ruff
└── requirements.txt         # Danh sách thư viện Python
```

## 8. Kiểm thử và biên dịch báo cáo

```powershell
# Kiểm tra quy chuẩn mã nguồn
ruff check src tests scripts

# Chạy bộ kiểm thử tự động
pytest -v

# Biên dịch Jupyter Book cục bộ
pip install -r requirements-book.txt
jupyter-book build book --all --warningiserror --keep-going
```

## 9. Tài liệu tham khảo trong kho

- [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md): Tổng quan yêu cầu đồ án và các hạng mục nộp bài.
- [docs/MILESTONE_1_CRAWLING.md](docs/MILESTONE_1_CRAWLING.md): Đặc tả kỹ thuật Milestone 1.
- [docs/MILESTONE_2_PARSING.md](docs/MILESTONE_2_PARSING.md): Đặc tả kỹ thuật Milestone 2.
- [docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md](docs/MILESTONE_3_MATCHING_AND_SUBMISSION.md): Đặc tả kỹ thuật Milestone 3, schema 6 bảng Parquet và Poster A2.
- [docs/M3_COLAB_RUNBOOK.md](docs/M3_COLAB_RUNBOOK.md): Hướng dẫn chạy Milestone 3 và xuất Hugging Face trên Colab CPU.
- [PLAN.md](PLAN.md): Kế hoạch thực hiện và hồ sơ bàn giao giữa các giai đoạn.
