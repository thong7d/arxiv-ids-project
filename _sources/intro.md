# Đồ án Nhập môn Khoa học Dữ liệu — Nhóm 13

**Chủ đề:** arXiv Project — Thu thập mã nguồn LaTeX, Phân tích cú pháp phân cấp và Pipeline Machine Learning Ghép nối Trích dẫn  
**Học phần:** Nhập môn Khoa học Dữ liệu — Khoa Công nghệ Thông tin, Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM

---

## 1. Giới thiệu nhóm và phạm vi dữ liệu

Nhóm 13 thực hiện thu thập và xử lý **15.000 bài báo arXiv** trong giai đoạn tháng 08–09/2025, chia thành ba dải độc lập không chồng lấn (5.000 bài báo cho mỗi thành viên):

| Thành viên | Phân nhóm | Vai trò chính | Dải arXiv ID phân công |
|:---|:---:|:---|:---|
| Phạm Minh Thông | Dải 1 | Trưởng nhóm, Kiến trúc hệ thống, Crawler (M1) | `2508.17872` – `2509.01046` (5.000 ID) |
| Nguyễn Tiến Thành | Dải 2 | Parser, Chuẩn hóa, Khử trùng lặp (M2) | `2509.01047` – `2509.06046` (5.000 ID) |
| Nguyễn Trịnh Quang | Dải 3 | Gán nhãn, Trích đặc trưng, Mô hình ML (M3) | `2509.06047` – `2509.11046` (5.000 ID) |

---

## 2. Nội dung báo cáo

Báo cáo kỹ thuật này tổng hợp thiết kế hệ thống, thống kê thực nghiệm và đánh giá hiệu năng trên môi trường Google Colab CPU theo từng giai đoạn của đồ án:

- **Chương 1 — Thu thập dữ liệu (Milestone 1):** Kiến trúc crawler tuân thủ quy tắc arXiv và Semantic Scholar, cơ chế kiểm định và đối soát toàn bộ 15.000 ID, xử lý ngoại lệ rút bài/S2 404 và thống kê benchmark trên Colab CPU.
- **Chương 2 — Phân tích phân cấp và Chuẩn hóa (Milestone 2):** Giải thuật xác định luồng biên dịch đa tệp LaTeX, dựng cây phân cấp tài liệu (`hierarchy.json`), chuẩn hóa toán học, bóc tách BibTeX (`refs.bib`), khử trùng lặp 2 cấp độ và đánh giá hiệu năng trên 15.000 bài báo.

Toàn bộ bảng số liệu và biểu đồ trong báo cáo được sinh tự động từ các tệp snapshot thực nghiệm bằng mã nguồn Python trong quá trình biên dịch Jupyter Book.

---

## 3. Các sản phẩm đầu ra khác của đồ án

- **Kho mã nguồn chung:** [github.com/thong7d/arxiv-ids-project](https://github.com/thong7d/arxiv-ids-project) (tích hợp trọn vẹn M1, M2, M3 và bộ kiểm thử tự động).
- **Bộ dữ liệu Hugging Face (cá nhân):** Mỗi thành viên xuất và công bố 6 bảng Sharded Parquet (`papers`, `references`, `elements`, `hierarchy`, `bibtex`, `predictions`) tương ứng với 5.000 bài báo được phân công.
- **Poster báo cáo:** Poster 1 trang khổ A2 dọc (`13.pptx`) tổng hợp kết quả toàn bộ 3 giai đoạn.
