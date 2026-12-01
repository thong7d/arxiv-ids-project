# Hướng Dẫn Vận Hành Milestone 3 trên Google Colab CPU (Nhóm 13 — FIT-HCMUS)

Tài liệu này hướng dẫn từng bước để mỗi thành viên (`23120364`, `23120358`, `23120345`) chạy trọn vẹn **Milestone 3 (Reference Matching Pipeline)** trên **Google Colab CPU**, xuất `predictions_<STUDENT_ID>.parquet`, và đồng bộ đủ **6 bảng Parquet** lên Hugging Face Dataset cá nhân.

---

## 1. Điều Kiện Tiên Quyết

Trước khi mở notebook [IDS13_M3_Colab.ipynb](../notebooks/IDS13_M3_Colab.ipynb), hãy đảm bảo:

1. **Google Drive chung** đã được gắn shortcut vào `My Drive` với đúng tên `IDS_Nhom13_Corpus_Backup`, trong đó có sẵn:
   - **Đầu vào M1 (Raw):** `m1-team-v4/<MSSV>/main/full/<MSSV>/raw/<yymm-id>/` (chứa `metadata.json`, `references.json`).
   - **Đầu vào M2 (Processed):** Gói nén chuẩn `m1-team-v4/<MSSV>/main/m2-processed-<MSSV>.tar.gz` (~215–225 MB, Cell 1 tự động giải nén ra SSD `/content` trong ~3 giây) hoặc thư mục giải nén `m1-team-v4/<MSSV>/main/processed/<MSSV>/<yymm-id>/`.
2. **Runtime Google Colab:** Chọn **Runtime → Change runtime type → CPU** (tuyệt đối không dùng GPU, toàn bộ pipeline chạy 100% ML truyền thống trên CPU).
3. **Colab Secrets (để upload Hugging Face ở Cell 5):**
   - Mở biểu tượng **Secrets** (hình chìa khóa ở thanh bên trái Colab).
   - Tạo secret tên **`HF_TOKEN`** với giá trị là Hugging Face **Write token** cá nhân và bật quyền **Notebook access**.
   - **Tuyệt đối không dán token vào code hoặc commit lên GitHub.**

---

## 2. Quy Trình Thực Hiện Từng Bước (Cell 1 → Cell 5)

### Bước 1 — Thiết lập Môi trường (Cell 1)
1. Chọn đúng **`STUDENT_ID`** của bạn (`23120364`, `23120358`, hoặc `23120345`).
2. Sửa **`HF_REPO_ID`** thành kho Hugging Face Dataset cá nhân của bạn (ví dụ: `thong7d/ids-arxiv-23120364`).
3. Chạy **Cell 1**. Hệ thống sẽ kiểm tra Runtime CPU, mount Drive, clone/pull mới nhất từ GitHub vào SSD `/content/arxiv-ids-project`, cài `requirements-colab-m3.txt`, và xác nhận tồn tại `RAW_DIR` & `PROC_DIR`.

### Bước 2 — Xuất 6 Bài Báo Mẫu & Gán Nhãn Thủ Công (Cell 2)
1. Chạy **Cell 2**. Hệ thống chọn tất định (`seed=42`) **6 bài báo** (5 bài chính + 1 bài dự phòng, mỗi bài có **≥ 20 BibTeX entries**) thuộc dải `STUDENT_ID` và lưu vào Drive tại:
   ```text
   IDS_Nhom13_Corpus_Backup/m1-team-v4/<MSSV>/main/m3/<MSSV>/
   ├── manual_template_<MSSV>.xlsx   # Khuyên dùng (có 2 sheet)
   ├── manual_template_<MSSV>.csv    # Bản CSV (UTF-8-SIG)
   └── manual_candidates_<MSSV>.json # Danh sách ứng viên tra cứu
   ```
2. **Cách điền file nhãn tay (`manual_template_<MSSV>.xlsx`):**
   - Tải file `.xlsx` về máy tính (mở bằng Excel hoặc Google Sheets).
   - Sheet `manual_labels` liệt kê từng BibTeX entry kèm Top-3 gợi ý (`suggested_cand_1..3`, `suggested_title_1..2`) **chỉ để tham khảo**.
   - Sheet `reference_catalog` chứa toàn bộ danh sách `references.json` hợp lệ của từng bài báo để bạn đối chiếu tiêu đề, tác giả và năm xuất bản.
   - Điền cột **`groundtruth_arxiv_id`** cho **tất cả các dòng** của ít nhất **5 bài báo** (tổng **≥ 100 entries/người**, mỗi bài **≥ 20 entries**):
     - Nếu BibTeX entry khớp với một bài trong `reference_catalog`: điền đúng arXiv ID chuẩn (ví dụ `1706.03762` hoặc `hep-th/9901001`).
     - Nếu BibTeX entry là sách, trang web, bài báo hội nghị không có bản arXiv trong `references.json`: điền **`null`** (hoặc để trống).
   - *(Khuyên dùng)* Điền thêm `confidence` (`high`/`medium`) và `note` cho các ca khó, sau đó nhờ 1 thành viên khác review chéo toàn bộ nhãn dương tính và ≥ 10% nhãn âm tính trước khi khóa.
3. Lưu file đã điền với tên **`manual_labels_<MSSV>.xlsx`** (hoặc **`manual_labels_<MSSV>.csv`**) và upload vào đúng thư mục `m1-team-v4/<MSSV>/main/m3/<MSSV>/` trên Drive.

> **Lưu ý kiểm định:** Hệ thống tự động báo lỗi nếu một `groundtruth_arxiv_id` không nằm trong `references.json` của bài báo đó, hoặc nếu chưa đủ tối thiểu 5 bài / 20 entries mỗi bài / 100 entries tổng cộng (khi bật `STRICT_MANUAL_COUNTS = True`).

### Bước 3 — Nạp Nhãn Tay, Chạy Auto-Labeling & Chia Tập Chống Leakage (Cell 3)
1. Chạy **Cell 3**. Hệ thống tự động tìm `manual_labels_<MSSV>.xlsx` (hoặc `.csv`), chạy luật **Automatic Labeling** độ chính xác cao cho **≥ 10% số bài còn lại** (mục tiêu **≥ 500 bài/người**), gán đủ $m$ entries mỗi bài.
2. Chia tập ở cấp bài báo (`random_state=42`):
   - **Test:** đúng 1 bài `manual` + 1 bài `auto`.
   - **Valid:** đúng 1 bài `manual` + 1 bài `auto`.
   - **Train:** toàn bộ bài `manual` và `auto` còn lại.
3. Kết quả (`entry_labels.parquet`, `split_manifest.json`, `auto_labeling_audit.json`) được ghi trên SSD `/content/` và tự động sao lưu về Drive (`m3/<MSSV>/labels/`).

### Bước 4 — Huấn Luyện 5 Mô Hình, Đánh Giá MRR@5, Ablation & Biểu Đồ Poster (Cell 4)
1. Chạy **Cell 4**. Toàn bộ bước trích đặc trưng 5 nhóm (với TF-IDF word & char 3–4 gram **chỉ `fit` trên tập Train**) được ghi cuốn chiếu từng bài báo ra SSD `/content/ids13_m3_work/<MSSV>/features/` để tránh nghẽn I/O Drive FUSE và giữ RAM thấp.
2. Huấn luyện và so sánh 5 mô hình CPU:
   - `heuristic_exact`, `weighted_similarity`, `logistic_regression`, `random_forest`, `hist_gradient_boosting`.
3. Khóa mô hình có **Validation MRR@5 cao nhất**, chấm điểm **Test MRR@5** (tính trên toàn bộ entries có nhãn, kể cả `null` tính `0`, kèm Bootstrap 95% CI), chạy **Feature Ablation** (4 cấu hình), **Error Analysis**, và xuất 3 biểu đồ PNG 300 DPI phục vụ Poster A2 (`model_comparison_mrr.png`, `feature_ablation_mrr.png`, `feature_distributions.png`).
4. Toàn bộ artifacts + `predictions_<MSSV>.parquet` được tự động đồng bộ về Drive (`m3/<MSSV>/`).

### Bước 5 — Xuất 6 Bảng Parquet, Validate & Upload Hugging Face (Cell 5)
1. Giữ mặc định **`DRY_RUN = True`** và chạy **Cell 5** lần đầu để kiểm tra:
   - Xuất đủ 6 bảng Sharded Parquet (ZSTD) và `README.md` Dataset Card tại `/content/ids13_m3_work/<MSSV>/hf_staging/dataset-<MSSV>/`.
   - Vượt qua 100% kiểm định `python -m ids_arxiv validate --stage hf --student-id <MSSV>`.
2. Khi thấy thông báo `[OK] All 6 Parquet tables conform to course schemas.`, bỏ tick **`DRY_RUN = False`** và chạy lại **Cell 5** để đẩy lên Hugging Face Dataset cá nhân (`https://huggingface.co/datasets/<HF_REPO_ID>`).

---

## 3. Kiểm Tra Kết Quả Trên Hugging Face Dataset Viewer

Sau khi Cell 5 hoàn tất upload:

1. Truy cập `https://huggingface.co/datasets/<HF_REPO_ID>` và mở tab **Dataset Viewer**.
2. Kiểm tra dropdown **Subset (Config)** hiển thị đủ đúng **6 bảng**:
   - `papers`
   - `references`
   - `elements`
   - `hierarchy`
   - `bibtex`
   - `predictions` (chỉ chứa các bài thuộc `train`, `valid`, `test`; cột `partition` chỉ nhận `train`/`valid`/`test`; có đủ `cand_1`..`cand_5`).
3. Kiểm tra streaming load từ Python:
   ```python
   from datasets import load_dataset

   repo_id = "<hf_username>/ids-arxiv-<MSSV>"
   for cfg in ("papers", "references", "elements", "hierarchy", "bibtex", "predictions"):
       ds = load_dataset(repo_id, cfg, split="train", streaming=True)
       print(cfg, "->", next(iter(ds), None))
   ```

---

## 4. Xử Lý Sự Cố & Phục Hồi Khi Google Colab Ngắt Kết Nối

Vì mọi đầu ra quan trọng đều được sao lưu tự động về `M3_DRIVE_DIR` trên Google Drive, bạn sẽ **không bị mất công sức** nếu Colab thu hồi runtime:

| Thời điểm bị ngắt | Cách khôi phục nhanh |
|---|---|
| Ngắt sau **Cell 2** | File `manual_template_<MSSV>.xlsx` đã nằm sẵn trên Drive. Chỉ cần điền nhãn, upload `manual_labels_<MSSV>.xlsx`, chạy lại **Cell 1 → Cell 3 → Cell 4 → Cell 5**. |
| Ngắt sau **Cell 3** | File `labels/entry_labels.parquet` đã được sao lưu trên Drive. Chạy lại **Cell 1**, bỏ qua Cell 2 & Cell 3, chạy thẳng **Cell 4** (Cell 4 tự động copy `entry_labels.parquet` từ Drive về `/content/`). |
| Ngắt sau **Cell 4** | File `predictions_<MSSV>.parquet`, báo cáo và biểu đồ đã lưu trên Drive. Chạy lại **Cell 1**, nhảy thẳng sang **Cell 5** để xuất và upload Hugging Face. |
| Lỗi `Missing HF_TOKEN` ở **Cell 5** | Kiểm tra biểu tượng **Secrets** bên trái Colab đã có key `HF_TOKEN` và bật toggle **Notebook access** chưa, sau đó chạy lại Cell 5. |
| Lỗi thiếu RAM khi trích đặc trưng | Khởi động lại Runtime (**Runtime → Restart session**), chạy lại **Cell 1 → Cell 4**. Pipeline đã xử lý cuốn chiếu từng bài báo ra Parquet nên rất hiếm khi tràn RAM CPU 12 GB. |
