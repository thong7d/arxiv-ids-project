"""Google Colab CPU runner for Milestone 2: inventory-guided SSD staging, CPU parsing, validation, and tar.gz backup."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import sys
import tarfile
import time
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ids_arxiv.discovery import to_dir_id
from ids_arxiv.parser import run_parsing_pipeline
from ids_arxiv.parser.m2_report import summarize_owner_processed
from ids_arxiv.storage import atomic_json
from ids_arxiv.validator import validate_processed_paper


def _copy_bytes_if_needed(src: Path, dst: Path, expected_size: int | None = None) -> None:
    if dst.is_file():
        if expected_size is not None and dst.stat().st_size == expected_size:
            return
        if expected_size is None and src.is_file() and dst.stat().st_size == src.stat().st_size:
            return
    data = src.read_bytes()
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)


def _stage_single_paper(args: Tuple[Path, Path]) -> int:
    """Copy a single paper's TeX/Bib/JSON inputs using `crawl_status.json` inventory (zero `os.walk`)."""
    src_paper, dst_paper = args
    status_path = src_paper / "crawl_status.json"
    if not status_path.is_file():
        return 0

    dst_paper.mkdir(parents=True, exist_ok=True)
    raw_status_bytes = status_path.read_bytes()
    (dst_paper / "crawl_status.json").write_bytes(raw_status_bytes)

    meta_path = src_paper / "metadata.json"
    if meta_path.is_file():
        _copy_bytes_if_needed(meta_path, dst_paper / "metadata.json")

    try:
        st = json.loads(raw_status_bytes.decode("utf-8"))
    except ValueError:
        st = {}

    versions = st.get("versions")
    if isinstance(versions, list) and versions:
        for vrec in versions:
            if not isinstance(vrec, dict) or vrec.get("state") != "downloaded":
                continue
            vnum = vrec.get("version")
            files_inv = vrec.get("files")
            if isinstance(vnum, int) and isinstance(files_inv, dict) and files_inv:
                for rel_path, finfo in files_inv.items():
                    low = rel_path.lower()
                    if not (low.endswith(".tex") or low.endswith(".bib")):
                        continue
                    exp_sz = finfo.get("bytes") if isinstance(finfo, dict) else None
                    sp = src_paper / f"v{vnum}" / rel_path
                    dp = dst_paper / f"v{vnum}" / rel_path
                    if sp.is_file():
                        _copy_bytes_if_needed(sp, dp, expected_size=exp_sz)
        return 1

    # Fallback only if legacy status lacked `versions[*].files`
    for root, _, files in os.walk(src_paper):
        rel = os.path.relpath(root, src_paper)
        if rel == ".":
            continue
        dst_sub = dst_paper / rel
        for fname in files:
            low = fname.lower()
            if low.endswith(".tex") or low.endswith(".bib"):
                _copy_bytes_if_needed(Path(root) / fname, dst_sub / fname)
    return 1


def stage_raw_to_ssd(
    drive_raw: Path,
    local_raw: Path,
    dir_ids: List[str],
    io_threads: int = 8,
) -> int:
    """Stage `dir_ids` from Drive to local SSD without calling `drive_raw.iterdir()` or `os.walk()`."""
    local_raw.mkdir(parents=True, exist_ok=True)
    tasks = [(drive_raw / did, local_raw / did) for did in dir_ids]
    t0 = time.monotonic()
    done = 0
    staged_present = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=io_threads) as pool:
        futures = [pool.submit(_stage_single_paper, t) for t in tasks]
        for fut in concurrent.futures.as_completed(futures):
            staged_present += fut.result()
            done += 1
            if done % 100 == 0 or done == len(tasks):
                elap = max(0.1, time.monotonic() - t0)
                rate = done / elap
                eta = (len(tasks) - done) / max(rate, 0.01) / 60.0
                print(
                    f"[STAGE] {done:,}/{len(tasks):,} ({100.0 * done / len(tasks):.1f}%) "
                    f"| {rate:.1f} bài/s | còn ~{eta:.1f}p",
                    flush=True,
                )
    return staged_present


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Milestone 2 parser on Google Colab CPU using inventory-guided SSD staging."
    )
    parser.add_argument(
        "--student-id",
        required=True,
        choices=("23120364", "23120358", "23120345"),
        help="Owner student ID shard to parse.",
    )
    parser.add_argument(
        "--drive-root",
        type=Path,
        default=Path("/content/drive/MyDrive/IDS_Nhom13_Corpus_Backup"),
        help="Mounted shared Google Drive root.",
    )
    parser.add_argument(
        "--ssd-root",
        type=Path,
        default=Path("/tmp/ids13-m2"),
        help="Colab local SSD working directory.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="Parser CPU worker processes on Colab (default: 2).",
    )
    parser.add_argument(
        "--io-threads",
        type=int,
        default=8,
        help="Concurrent Drive FUSE read threads during staging (default: 8).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional pilot limit (e.g. 20 or 30).",
    )
    parser.add_argument(
        "--cold-benchmark",
        action="store_true",
        help="Disable resume cache to measure cold-start full benchmark on Colab CPU.",
    )
    args = parser.parse_args()

    if os.getenv("COLAB_GPU", "0") not in ("0", ""):
        raise SystemExit("Select CPU runtime on Google Colab for the course M2 benchmark.")

    import pandas as pd

    owner = args.student_id
    project_root = Path(__file__).resolve().parents[1]
    manifest_path = args.drive_root / "m1-final-v3" / "manifests" / "papers.parquet"
    drive_base = args.drive_root / "m1-team-v4" / owner / "main"
    drive_raw = drive_base / "full" / owner / "raw"
    drive_processed = drive_base / "processed" / owner
    drive_bench = drive_base / "benchmark_m2" / owner
    drive_archive = drive_base / f"m2-processed-{owner}.tar.gz"
    drive_owner_report = drive_base / f"m2-owner-report-{owner}.json"

    if not manifest_path.is_file():
        raise SystemExit(f"Verified manifest not found: {manifest_path}")
    if not drive_raw.is_dir():
        raise SystemExit(f"Raw shard directory not found on Drive: {drive_raw}")

    df = pd.read_parquet(manifest_path)
    df = df[df["owner_student_id"].astype(str) == owner]
    dir_ids = [
        str(r.dir_id) if hasattr(r, "dir_id") else to_dir_id(str(r.arxiv_id))
        for r in df.itertuples()
    ]
    if args.limit is not None:
        dir_ids = dir_ids[: args.limit]

    local_owner_root = args.ssd_root / owner
    local_raw = local_owner_root / "raw"
    local_processed = local_owner_root / "processed"
    local_bench = local_owner_root / "benchmark_m2"

    print(
        f"[1/4] Staging {len(dir_ids):,} papers for {owner} via manifest+inventory ({args.io_threads} threads) ...",
        flush=True,
    )
    staged_count = stage_raw_to_ssd(drive_raw, local_raw, dir_ids, io_threads=args.io_threads)
    print(f"      Staged {staged_count:,}/{len(dir_ids):,} raw folders on SSD.", flush=True)

    print(f"[2/4] Running M2 parser on SSD (workers={args.workers}) ...", flush=True)
    summary = run_parsing_pipeline(
        input_dir=local_raw,
        output_dir=local_processed,
        manifest_path=manifest_path,
        student_id=owner,
        members_config=project_root / "configs" / "members.csv",
        resume=not args.cold_benchmark,
        workers=args.workers,
        limit=args.limit,
        benchmark_dir=local_bench,
    )
    print(f"      Parse wall={summary['wall_seconds']:.1f}s | TeX OK={summary.get('tex_parse_success_rate')}", flush=True)

    print("[3/4] Validating processed outputs & summarizing on SSD ...", flush=True)
    failures = []
    for pdir in sorted(local_processed.iterdir()):
        if not pdir.is_dir() or pdir.name.startswith("."):
            continue
        vres = validate_processed_paper(pdir)
        if not vres["valid"]:
            failures.append(vres)
    val_payload = {
        "checked": summary["processed_publications"],
        "failed": len(failures),
        "failures": failures[:50],
    }
    atomic_json(local_processed / f"validation_m2-{owner}.json", val_payload)
    if failures:
        raise SystemExit(f"Validation failed on {len(failures)} publications: {failures[:3]}")

    owner_report = summarize_owner_processed(
        owner,
        local_processed,
        expected_count=len(dir_ids),
        benchmark_summary=summary,
    )

    print("[4/4] Saving tar.gz archive, summary, validation & benchmark to Drive ...", flush=True)
    drive_processed.mkdir(parents=True, exist_ok=True)
    drive_bench.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        local_processed / f"parse_summary-{owner}.json",
        drive_processed / f"parse_summary-{owner}.json",
    )
    shutil.copy2(
        local_processed / f"validation_m2-{owner}.json",
        drive_processed / f"validation_m2-{owner}.json",
    )
    atomic_json(drive_owner_report, owner_report)
    for bf in local_bench.glob("*"):
        if bf.is_file():
            shutil.copy2(bf, drive_bench / bf.name)

    if args.limit is None:
        local_tar = local_owner_root / drive_archive.name
        with tarfile.open(local_tar, "w:gz") as tar:
            tar.add(local_processed, arcname=owner)
        shutil.copy2(local_tar, drive_archive)

    print(f"[DONE] Milestone 2 completed cleanly for {owner}!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
