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

# Chương 1: Thu thập dữ liệu — Milestone 1

## 1.1. Phạm vi và tình trạng báo cáo

Báo cáo phân biệt dữ liệu đã thu được, kết quả đã kiểm định và ngoại lệ chưa thu
được. Không cộng ngoại lệ vào số tải thành công. Dải chưa có audit đầy đủ để tỉ lệ
đạt là **N/A**, không suy ra bằng 0 hay lấy cờ success của crawler cũ.

Nhóm được giao ba dải, tổng cộng 15.000 ID. Manifest discovery đã xác minh là đầu
vào chung; ID tìm kiếm không trả về vẫn được giữ để đối soát, không tự loại khỏi
mẫu số. Nguồn: [đề M1](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/crawling/).

```{code-cell} python3
:tags: [hide-input]

import os
import sys
from pathlib import Path
from IPython.display import HTML, Markdown, display

project = next((p for p in [Path.cwd(), *Path.cwd().parents]
                if (p / "src/ids_arxiv/m1_report.py").is_file()), None)
if project is not None:
    sys.path.insert(0, str(project / "src"))
from ids_arxiv.m1_report import (
    load_snapshot,
    coverage_table,
    coverage_figure,
    interactive_coverage_html,
    interactive_checkpoint_timeline_html,
    interactive_m1_size_benchmark_html,
    member_label,
)

candidates = [
    project / "book/m1_report_snapshot.json" if project else Path("m1_report_snapshot.json"),
    project / "artifacts/m1-report/snapshot.json" if project else Path("m1-report-snapshot.json"),
]
default_path = next((p for p in candidates if p.is_file()), candidates[0])
snapshot_path = Path(os.environ.get("IDS_M1_REPORT_SNAPSHOT", str(default_path)))
snapshot = load_snapshot(snapshot_path) if snapshot_path.is_file() else None
if snapshot is None:
    display(Markdown("**BẢN ĐANG CHUẨN BỊ:** chưa cung cấp snapshot có bằng chứng. "
                     "Không có số liệu minh họa được giả làm kết quả thực nghiệm."))
else:
    all_closed = all(bool(item.get("operational_closed")) for item in snapshot["owners"].values())
    status_text = (
        "cả 3/3 dải (15.000 ID) đã chốt vận hành (`operational_closed=True`); "
        "các ngoại lệ `verified_exception` và `references_unavailable` không cộng vào tải thành công và chờ xác nhận học thuật."
        if all_closed
        else "báo cáo tiến độ, chưa xác nhận hoàn tất M1 toàn nhóm."
    )
    display(Markdown(f"**Snapshot:** {snapshot['generated_at']}  \n"
                     f"**Manifest SHA-256:** `{snapshot['discovery_manifest_sha256']}`  \n"
                     f"**Trạng thái:** {status_text}"))
```

## 1.2. Thiết kế và luồng thực hiện

Một source Python phục vụ cả ba thành viên; notebook chỉ chọn MSSV, chuẩn bị
Secrets/Drive, khởi chạy và hiển thị. Dải ID xác định namespace dữ liệu, không phụ
thuộc người đang hỗ trợ chạy. Mỗi runtime chỉ có một workflow crawler/audit; cùng
một dải chỉ giao cho một runtime. Drive FUSE không được coi là khóa phân tán.

Luồng thực tế: manifest → đối soát/import cache bằng checksum → metadata theo
phiên bản → source từng phiên bản → toàn bộ references S2 → ngày submission của
references arXiv → kiểm định local → commit có readback → checkpoint → audit → chốt.

- **Discovery/version:** Atom theo ID và version, kết hợp dữ liệu ngày có nguồn
  gốc arXiv. Không chép title/ngày bản mới nhất cho bản cũ chưa có bằng chứng.
- **Source:** chỉ trích `.tex`/`.bib` lên SSD local (`SOURCE_SUFFIXES = {".tex", ".bib"}`). Ảnh/binary và các tệp biên dịch trung gian `.bbl` không được trích vào corpus; không sửa lệnh `figure`/`includegraphics` trong TeX (các bài không có `.bib` vẫn được bù bằng `\bibitem` và trích xuất mục References viết tay ở M2). PDF-only/non-TeX hợp lệ có trạng thái rõ ràng và thư mục source rỗng.
- **References:** giữ toàn bộ snapshot S2 và view riêng cho references mang arXiv ID (`ref_submission_date` đối soát từ arXiv Atom API theo `id_list`, không suy diễn từ `publicationDate` của S2). Không dùng view đã lọc để tuyên bố giữ đầy đủ references.
- **Commit:** ghi marker cuối, kiểm hash và đọc lại. Upload lỗi giữ staging để resume; không xóa bản tốt chỉ vì một lần cào lại không hoàn chỉnh.
- **Mạng:** các runtime dùng lịch UTC chung cho arXiv, pacing tối thiểu `>= 3.0s` giữa hai lần bắt đầu request kế tiếp qua `SharedQuota` (kèm exponential backoff + tôn trọng `Retry-After` khi gặp 429/5xx, một kết nối tại một thời điểm) và batch prefetch `id_list` (`100` bài/lần) để xử lý xen kẽ dữ liệu đã tải; mỗi tài khoản dùng Secrets cá nhân. Đổi email/key không tạo thêm quota arXiv và không bảo đảm S2 hết 429.

Thư viện chính: `requests`, `pandas`, `pyarrow`, `psutil`, `pydantic`. Các module
`crawler/runner.py`, `checkpoint.py`, `workflow.py`, `finalize.py`, `audit_journal.py`
thực hiện xử lý. `pytest` kiểm thử lỗi giả lập, không thay thế audit corpus thật.

## 1.3. Retry và ngoại lệ

Workflow giới hạn ba lượt pipeline có hoạt động HTTP/timeout mỗi bài; một lượt có
thể gồm retry hữu hạn tại HTTP client. Chờ UTC/cooldown không tính như lượt lỗi mới.
Hết ngân sách chỉ dừng tự động và tạo hồ sơ cần xem xét, **không chứng minh bài không
tồn tại**. Hết phiên còn việc thì resume, không coi mọi ID chưa xử lý là ngoại lệ.

Audit kiểm toàn bộ ID của dải, với I/O có deadline và checkpoint chunk/index trên
Drive. Resume đối chiếu manifest, validator, bằng chứng và commit marker. Corpus
phải đứng yên; sửa raw ngoài pipeline yêu cầu audit mới, không dùng cache kết luận.

| Phân loại | Ý nghĩa | Tính tải thành công? |
|---|---|---|
| `full_success` | Đạt source, metadata/version, references và hash | Có |
| `verified_exception` | Thiếu source có bằng chứng rút đúng ID/version | Không |
| `references_unavailable` | S2 404 có bằng chứng, phần còn lại đạt | Không; chờ xác nhận học thuật |
| `pending` | Lỗi dữ liệu/I/O hoặc chưa đủ bằng chứng | Không |
| Chưa audit | Chưa có đủ 5.000 đánh giá được đối soát | Chưa kết luận |

`operational_closed` cho phép dừng mạng với hồ sơ đầy đủ; không đồng nghĩa 5.000
lượt tải thành công, `collection_closed`, hay giảng viên đã chấp thuận ngoại lệ.

## 1.4. Coverage đã kiểm định

Bảng và biểu đồ tạo lại khi build Book từ snapshot thống kê; không dùng ảnh chụp
Monitor và không thay số liệu thiếu bằng dữ liệu mẫu.

```{code-cell} python3
:tags: [hide-input]

if snapshot is not None:
    display(HTML(interactive_coverage_html(snapshot, hide_student_id=True)))
    table = coverage_table(snapshot, hide_student_id=True)
    display(HTML(table.astype(object).where(table.notna(), "N/A").to_html(border=0)))
    display(coverage_figure(snapshot, hide_student_id=True))
    import matplotlib.pyplot as plt
    plt.close("all")
```

Mẫu số tỉ lệ tải đạt là toàn bộ ID được giao. Dải chưa audit chỉ có tiến độ crawler,
không phải kết quả kiểm định của hợp đồng dữ liệu hiện tại.

### Thống kê dung lượng và references

Các số đo sau chỉ có khi thu marker từ corpus đã đóng băng sau audit. Trung bình
source trước/sau dùng cùng cohort bài có đủ số đo giải nén cho mọi version; không
trộn PDF-only hoặc missing vào dưới dạng số 0. Số references lấy trung bình trên
các snapshot S2 thành công, gồm cả trường hợp rỗng hợp lệ; mẫu số được ghi riêng.

```{code-cell} python3
:tags: [hide-input]

if snapshot is not None:
    import pandas as pd
    rows = []
    for owner, item in snapshot["owners"].items():
        stats = item.get("corpus_statistics") or {}
        before_b = stats.get("mean_before_uncompressed_bytes")
        after_b = stats.get("mean_after_tex_bib_bytes")
        total_b = stats.get("observed_tex_bib_bytes")
        mean_all = stats.get("mean_all_references")
        mean_arx = stats.get("mean_arxiv_references")
        rows.append({"Thành viên": member_label(owner, hide_student_id=True),
                     "Marker đã đọc": f"{stats['observed_committed_markers']:,}" if stats.get("observed_committed_markers") is not None else None,
                     "Cohort kích thước": f"{stats['paired_size_papers']:,}" if stats.get("paired_size_papers") is not None else None,
                     "TB trước lọc (MB)": round(before_b / (1024 ** 2), 2) if isinstance(before_b, (int, float)) else None,
                     "TB TeX/Bib (KB)": round(after_b / 1024, 1) if isinstance(after_b, (int, float)) else None,
                     "Tổng TeX/Bib (GB)": round(total_b / (1024 ** 3), 2) if isinstance(total_b, (int, float)) else None,
                     "Refs TB (S2)": round(mean_all, 1) if isinstance(mean_all, (int, float)) else None,
                     "Refs TB (arXiv)": round(mean_arx, 1) if isinstance(mean_arx, (int, float)) else None})
    sizes = pd.DataFrame(rows).set_index("Thành viên")
    display(HTML(sizes.astype(object).where(sizes.notna(), "N/A").to_html(border=0)))
    display(HTML(interactive_m1_size_benchmark_html(snapshot, hide_student_id=True)))
```

Đây là số đo đã ghi bởi crawler, không phải một lần kiểm định byte mới. Tổng byte
TeX/Bib không được gọi là tổng storage output; dung lượng JSON, log, checkpoint và
filesystem phải được đo riêng. N/A nghĩa chưa thu số đo, không phải giá trị bằng 0.

## 1.5. Benchmark và phạm vi đo

Benchmark cuối phải bao phủ toàn bộ nhóm trên Colab CPU, tính delay, retry và
backoff; nhiều phiên giữ log để đối chiếu. Snapshot phân biệt tổng worker-seconds
với hợp khoảng thời gian các phiên đã kết thúc. Không cộng thời gian worker song
song rồi gọi đó là wall-clock toàn hệ thống.

```{code-cell} python3
:tags: [hide-input]

if snapshot is not None:
    import pandas as pd
    rows = []
    for owner, item in snapshot["owners"].items():
        measured = item["benchmark"]
        worker_s = measured.get("measured_worker_seconds")
        avg_ram = measured.get("average_process_tree_rss_bytes")
        peak_ram = measured.get("peak_single_worker_rss_bytes")
        cov_cnt = measured.get("coverage_count")
        rows.append({"Thành viên": member_label(owner, hide_student_id=True),
                     "Phiên kết thúc": f"{measured.get('completed_sessions')}/{measured.get('session_count')}",
                     "Tổng giờ worker (gồm retry/delay)": round(worker_s / 3600, 2) if isinstance(worker_s, (int, float)) else None,
                     "ID có log": f"{cov_cnt:,}" if isinstance(cov_cnt, int) else None,
                     "RAM TB (MB)": round(avg_ram / (1024 ** 2), 1) if isinstance(avg_ram, (int, float)) else None,
                     "Peak RSS (MB)": round(peak_ram / (1024 ** 2), 1) if isinstance(peak_ram, (int, float)) else None,
                     "Môi trường": "Colab CPU" if measured.get("all_sessions_colab") else "Khác"})
    performance = pd.DataFrame(rows).set_index("Thành viên")
    display(HTML(performance.astype(object).where(performance.notna(), "N/A").to_html(border=0)))
```

RAM trung bình = tổng byte-seconds / tổng thời gian lấy mẫu; không trung bình không
trọng số giữa phiên. Peak một worker không chứng minh peak tổng RAM khi nhiều
runtime hoạt động. `mean/p50/p95` trên Monitor là mẫu lượt xử lý gần đây có cache;
không gọi đó là cold benchmark hay speedup đã chứng minh.

**Phân tích nguyên nhân tổng giờ worker cao hơn mức tham khảo (`7–8 giờ / 5.000 ID`):**
- **Thời gian xử lý mỗi lượt thực tế rất thấp:** Theo log `requests-*.jsonl`, thời gian trung bình mỗi lượt thử (`mean_attempt_seconds`) chỉ đạt **0.77 giây** (Dải 1: `134,998` lượt), **0.78 giây** (Dải 2: `54,214` lượt) và **1.70 giây** (Dải 3: `33,414` lượt).
- **Phần lớn thời gian nằm ở chờ giới hạn tốc độ, cooldown 429 và các đợt `repair`:** Tổng giờ worker (`29.74h` / `11.99h` / `15.79h`) bao gồm toàn bộ thời gian ngủ tuân thủ `>= 3.0s` của arXiv, chờ cooldown **HTTP 429 của Semantic Scholar (`60–125 giây/lần`)**, cùng nhiều đợt `repair` bổ sung cho các bài thiếu ngày/trích dẫn.
- **Bao gồm cả tác vụ kiểm định và I/O Drive FUSE:** Các phiên đo đồng thời tính cả thời gian xác minh bằng chứng rút bài (`arxiv.org/abs/<id>vN`), kiểm tra hash SHA-256, đọc lại xác nhận (`readback`) và ghi checkpoint lên Google Drive FUSE.

Ghi chú phạm vi số liệu ở bảng trên: số liệu `ID có log` (`14.890 / 15.000` bài có log `requests-*.jsonl`; `110` ID còn lại đến từ cache đã xác minh trước đó hoặc phiên ngắt giữa chừng), `CPU Colab`, `RAM` (trung bình có trọng số theo `ram_byte_seconds / sample_seconds` và đỉnh RSS đơn worker) và dung lượng trung bình giải nén trước/sau lọc (`13.621` bài cùng cohort; `PDF-only` tách riêng) đều đã thu đầy đủ từ snapshot đóng băng; phần thời gian lịch giữa các phiên thủ công không gộp vào `worker-seconds`. `initial_bytes` là kích thước thành viên archive **giải nén trước lọc**, không phải byte tải mạng nén.

## 1.6. Thử nghiệm S2 có kiểm soát

Phép thử riêng dừng/checkpoint đúng worker, dùng cùng key/quota và tối đa sáu
request trên hai paper của Quang. So sánh page-size 1.000, endpoint chi tiết paper
kèm `referenceCount`, và page-size 100; đảo thứ tự cho paper thứ hai. Không đổi IP
hay tăng quota. Kiểm tra số references và hash snapshot chuẩn hóa trước khi xét
hiệu năng. Đây là thử nghiệm nhỏ, **không phải benchmark cuối toàn nhóm**.

```{code-cell} python3
:tags: [hide-input]

import json
import pandas as pd
probe_candidates = [
    project / "book/m1_s2_experiment.json" if project else Path("m1_s2_experiment.json"),
    project / "artifacts/M1_S2_CONTROLLED_RESULT_20261117.json" if project else Path("m1-s2-experiment.json"),
]
probe_default = next((p for p in probe_candidates if p.is_file()), probe_candidates[0])
probe_path = Path(os.environ.get("IDS_M1_S2_EXPERIMENT", str(probe_default)))
if probe_path.is_file():
    probe = json.loads(probe_path.read_text(encoding="utf-8"))
    attempts = probe["attempts"]
    assert probe["state"] == "finished" and 0 < len(attempts) <= 6
    assert sum(len(row.get("events", [])) for row in attempts) <= 6
    display(Markdown(f"**Thời điểm kết thúc phép thử:** {probe['finished_at']}"))
    trial = pd.DataFrame([{"Paper": row["arxiv_id"], "Phương án": row["route"],
                           "HTTP": row.get("http_status"), "References nhận": row.get("raw_count"),
                           "Lời gọi (s)": round(row["elapsed_seconds"], 3),
                           "Snapshot hoàn chỉnh": row.get("snapshot_complete", False)} for row in attempts])
    display(HTML(trial.astype(object).where(trial.notna(), "N/A").to_html(index=False, border=0)))
else:
    display(Markdown("Chưa cung cấp log thử nghiệm S2; không tự tạo kết quả minh họa."))
```

Khoảng nghỉ quota trước lời gọi không nằm trong cột thời gian lời gọi ở bảng này.
Kết quả chỉ có thể xác nhận tính tương đương của snapshot thành công trong mẫu đã
quan sát. Những lời gọi 429 không phải snapshot rỗng hợp lệ. Chưa có đủ bằng chứng
speedup tổng quát thì giữ phương án hiện hành; không tăng concurrency hoặc thử vô
hạn để tìm một kết quả đẹp. Log thử nghiệm tách biệt log benchmark dữ liệu chính.

## 1.7. Tái lập và giới hạn

Chạy `scripts/collect_m1_report.py` tạo snapshot, rồi build bằng
`requirements-book.txt`. Collector chỉ đọc, không crawl, sửa raw hay chạy M2/M3.
Quét log đầy đủ khi crawler đã checkpoint để không tranh I/O Drive. Hướng dẫn:
`docs/M1_REPORT_RUNBOOK.md` trong code repository.

Kết quả gắn manifest/audit/source SHA và timestamp. Báo cáo nêu coverage chưa đủ,
ngoại lệ S2 và phép đo chưa có, không dùng tests xanh làm bằng chứng hoàn tất
15.000 bài. Mã nguồn (`github.com/thong7d/arxiv-ids-project`) và trang báo cáo
Jupyter Book (`thong7d.github.io/arxiv-ids-project/`) được biên dịch và phát hành
từ cùng một repository chung của nhóm theo quy định đồ án.

## 1.8. Lịch sử phiên bản, các mốc Checkpoint & Quyết định thiết kế

```{code-cell} python3
:tags: [hide-input]

display(HTML(interactive_checkpoint_timeline_html()))
```

### Các quyết định thiết kế kỹ thuật trọng tâm

1. **Thư mục dữ liệu chuẩn duy nhất (`m1-team-v4`):**
   - `m1-pilot-v3/` lưu dấu vết vượt cổng pilot 30 bài ban đầu.
   - `m1-final-v3/` chứa bảng phân công gốc đã xác minh (`m1-final-v3/manifests/papers.parquet`, 15.000 ID) và kho cache `.tex`/`.bib` từ Protocol 3 (chỉ dùng để tái sử dụng nội dung file nguồn đã tải, không phải đầu ra cuối).
   - **`m1-team-v4/<owner>/main/full/<owner>/` là thư mục kết quả chính thức duy nhất của M1 (Protocol 4)** cho cả 3 dải ID (`15.000` bài báo), chứa đầy đủ `raw/`, `audit-result.json`, `closure.json`, `closure-evidence.json`, `exceptions.json`, `repair-history/` và `benchmark/`.
2. **Tổ chức `references.json` ở cấp bài báo kèm ngày phiên bản trong `metadata.json`:**
   - Do Semantic Scholar Graph API trả về danh sách trích dẫn cho toàn bộ bài báo (`arXiv:<id>`) mà không phân tách theo từng bản sửa `v1, v2, ...`, nhóm lưu một snapshot trích dẫn chung (`references_all.json` và bản lọc arXiv `references.json`, trường `references_scope: "publication_snapshot_shared_across_versions"`) cùng danh sách `version_dates` / `version_metadata` của từng phiên bản trong `metadata.json`.
3. **Xử lý các phiên bản `/src/<id>v<n>` trả lỗi HTTP 404 và bài chỉ có PDF:**
   - Khi metadata ghi nhận phiên bản `vN` nhưng endpoint `export.arxiv.org/src/<id>v<N>` trả `HTTP 404` (tác giả rút bài hoặc ẩn mã nguồn), hệ thống ghi nhận trạng thái `state: "not_found", error: "HTTP 404", files: {}` trong `crawl_status.json`, xác minh chéo trang `arxiv.org/abs/<id>v<N>` vào `closure-evidence.json`, và **giữ nguyên bản ghi phiên bản rỗng** (tương tự `pdf_only`) xuyên suốt sang `hierarchy.json` của M2 thay vì xóa bỏ phiên bản đó.
4. **Xử lý ngoại lệ Semantic Scholar (HTTP 404 & Rate Limit 429):**
   - Các bài đã hoàn tất 100% mã nguồn `.tex`/`.bib` và metadata từ arXiv nhưng Semantic Scholar trả `HTTP 404` (chưa lập chỉ mục) hoặc bị giới hạn tốc độ sau các đợt repair có kiểm soát được ghi nhận minh bạch vào `exceptions.json` và `repair-history/http-events-*.jsonl`, không tự ý lấy `.bib` điền giả làm kết quả trả về của API S2 ở M1.
