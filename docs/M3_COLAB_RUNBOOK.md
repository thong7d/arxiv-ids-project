# Hướng Dẫn Vận Hành Milestone 3 Gộp Cả Nhóm trên Google Colab CPU (Nhóm 13 — FIT-HCMUS)

Tài liệu này hướng dẫn chạy **Milestone 3 (Reference Matching Pipeline)** theo chế độ **gộp cả 3 thành viên (`23120364`, `23120358`, `23120345` — 15.000 bài báo)** trên **Google Colab CPU**, sau đó tự động xuất 3 file `predictions_<MSSV>.parquet` riêng để từng thành viên đẩy đủ **6 bảng Parquet** lên Hugging Face Dataset cá nhân.

---

## 1. Điều Kiện Tiên Quyết

Trước khi mở notebook [IDS13_M3_Colab.ipynb](../notebooks/IDS13_M3_Colab.ipynb), hãy đảm bảo:

1. **Google Drive chung** (`IDS_Nhom13_Corpus_Backup`) đã gắn shortcut vào `My Drive`, có sẵn dữ liệu M1 + M2 của cả 3 thành viên `oid ∈ {23120364, 23120358, 23120345}`:
   - **M1 Raw:** `m1-team-v4/<oid>/main/full/<oid>/raw/<dir_id>/`
   - **M2 Processed:** `m1-team-v4/<oid>/main/m2-processed-<oid>.tar.gz` (Cell 1 tự động giải nén ra SSD `/content/ids13_m3_m2_ssd/` trong ~9 giây tổng cộng cho cả 15.000 bài).
2. **Runtime Google Colab:** Chọn **Runtime → Change runtime type → CPU** (không cần GPU, không cần Gemini hay arXiv API key).
3. **Colab Secrets (chỉ cần ở Cell 5 khi upload HF):** Lưu **`HF_TOKEN`** (Hugging Face Write token cá nhân) và bật **Notebook access**.

---

## 2. Quy Trình 5 Cell (Chế độ Gộp Cả Nhóm)

### Cell 1 — Chuẩn bị Môi trường & Bung M2 của 3 Thành Viên ra SSD (~30 giây)
- Kiểm tra Runtime CPU, mount Drive, `git pull` mới nhất từ GitHub, cài `requirements-colab-m3.txt`, và giải nén cả 3 gói `m2-processed-<oid>.tar.gz` ra SSD local `/content/ids13_m3_m2_ssd/`.

### Cell 2 — Xuất 6 Bài Báo Mẫu cho Từng Thành Viên (~10 giây)
- Chọn `TARGET_STUDENT = "ALL"` để xuất cùng lúc 3 bộ file mẫu (6 bài/người $\times$ 3 = **18 bài dự phòng**, mỗi bài $\ge 20$ BibTeX entries) lưu vào:
  - Thư mục gom chung: `m1-team-v4/m3-group/manual_templates/`
  - Và từng thư mục cá nhân: `m1-team-v4/<oid>/main/m3/<oid>/`
- **Cách điền file nhãn tay (`manual_template_<oid>.xlsx`):**
  1. Mỗi thành viên tải file `.xlsx` của mình về (sheet `manual_labels` để điền nhãn, sheet `reference_catalog` để tra danh sách `references.json`).
  2. Điền cột **`groundtruth_arxiv_id`** cho **tất cả các dòng** của ít nhất **5 bài báo** (tổng $\ge 100$ entries/người, cả nhóm $\ge 300$ entries):
     - Nếu khớp 1 bài trong `reference_catalog`: nhập đúng arXiv ID (ví dụ `1706.03762`).
     - Nếu không có bài arXiv tương ứng: điền **`null`** (hoặc để trống).
  3. Lưu thành **`manual_labels_<oid>.xlsx`** (hoặc `.csv`) và upload lên `m1-team-v4/m3-group/manual_labels/` (hoặc `m1-team-v4/<oid>/main/m3/<oid>/`).

### Cell 3 — Gộp 3 File Nhãn Tay + Auto-Label ($\ge 1.500$ Bài) + Chia Tập Chống Leakage
- Tự động nạp đủ 3 file `manual_labels_23120364`, `manual_labels_23120358`, `manual_labels_23120345`, kiểm định chuẩn đề bài (`STRICT_MANUAL_COUNTS = True`).
- Chạy gán nhãn tự động high-precision cho $\ge 500$ bài/người ($\ge 1.500$ bài cả nhóm), in tiến độ sau mỗi 100 bài.
- Chia tập ở cấp bài báo (`random_state = 42`):
  - **Test:** 3 bài `manual` + 3 bài `auto` = **6 bài** (mỗi thành viên đúng 1 manual + 1 auto).
  - **Valid:** 3 bài `manual` + 3 bài `auto` = **6 bài** (mỗi thành viên đúng 1 manual + 1 auto).
  - **Train:** Toàn bộ các bài còn lại (~1.500+ bài).
- Lưu `entry_labels.parquet`, `split_manifest.json`, `auto_labeling_audit.json` về `m1-team-v4/m3-group/labels/`.

### Cell 4 — Huấn Luyện Mô Hình Chung Nhóm 13, Đánh Giá MRR@5, Biểu Đồ Poster & Tách 3 File Predictions
- Trích xuất 5 nhóm đặc trưng cuốn chiếu lên SSD `/content/` (TF-IDF **chỉ `fit` trên tập Train**).
- Huấn luyện và so sánh 5 mô hình CPU (`heuristic_exact`, `weighted_similarity`, `logistic_regression`, `random_forest`, `hist_gradient_boosting`), khóa mô hình tốt nhất theo **Pooled Validation MRR@5**.
- Đánh giá **Pooled Test MRR@5** kèm bảng phân rã theo **Manual / Auto / từng thành viên (`23120364`, `23120358`, `23120345`)**, Bootstrap 95% CI, Feature Ablation (4 cấu hình), Error Analysis ($\ge 20$ lỗi), và 3 biểu đồ PNG 300 DPI phục vụ Poster A2 lưu tại `m1-team-v4/m3-group/plots/`.
- Tự động tách và sao lưu 3 file cá nhân:
  - `m1-team-v4/23120364/main/m3/23120364/predictions_23120364.parquet`
  - `m1-team-v4/23120358/main/m3/23120358/predictions_23120358.parquet`
  - `m1-team-v4/23120345/main/m3/23120345/predictions_23120345.parquet`

### Cell 5 — Xuất 6 Bảng Parquet & Upload Hugging Face Cá Nhân (Từng Thành Viên Chạy Riêng)
1. Từng thành viên mở notebook bằng tài khoản Colab của mình (có `HF_TOKEN` cá nhân trong Secrets), chạy **Cell 1**, bỏ qua Cell 2–4 (vì `predictions_<MSSV>.parquet` đã có sẵn trên Drive!), nhảy thẳng xuống **Cell 5**.
2. Chọn `UPLOAD_STUDENT_ID` của mình và điền `HF_REPO_ID` cá nhân.
3. Chạy thử `DRY_RUN = True` để kiểm tra 6 bảng Parquet xanh 100%, rồi bỏ tick `DRY_RUN = False` để upload lên Hugging Face.

---

## 3. Kiểm Tra 6 Bảng Trên Hugging Face Dataset Viewer

Sau khi Cell 5 hoàn tất, truy cập `https://huggingface.co/datasets/<HF_REPO_ID>` và kiểm tra đủ 6 config: `papers`, `references`, `elements`, `hierarchy`, `bibtex`, `predictions` (hoặc kiểm tra streaming bằng `datasets.load_dataset(repo_id, cfg, split="train", streaming=True)`).

---

## 4. Phục Hồi Khi Colab Ngắt Kết Nối

- Ngắt sau **Cell 3**: `m1-team-v4/m3-group/labels/entry_labels.parquet` đã lưu trên Drive → chỉ cần chạy lại **Cell 1 → Cell 4**.
- Ngắt sau **Cell 4**: 3 file `predictions_<MSSV>.parquet` và toàn bộ báo cáo/biểu đồ đã lưu trên Drive → chỉ cần chạy lại **Cell 1 → Cell 5**.
