"""Google Colab CPU runner for Milestone 2: stages raw shard to local SSD, parses, validates, and syncs to Drive."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ids_arxiv.parser import run_parsing_pipeline
from ids_arxiv.storage import atomic_json
from ids_arxiv.validator import validate_processed_paper


def stage_raw_to_ssd(drive_raw: Path, local_raw: Path) -> int:
    """Sync raw `.tex`/`.bib`/`metadata.json`/`crawl_status.json` from Drive to Colab SSD.

    Excludes heavy S2 `references_all.json` & `references.json` which M2 does not use,
    cutting Google Drive FUSE metadata/read overhead by more than half.
    """
    local_raw.mkdir(parents=True, exist_ok=True)
    if shutil.which("rsync"):
        subprocess.run(
            [
                "rsync",
                "-rt",
                "--inplace",
                "--exclude=references_all.json",
                "--exclude=references.json",
                "--exclude=*.tmp",
                f"{drive_raw}/",
                f"{local_raw}/",
            ],
            check=True,
        )
    else:
        shutil.copytree(drive_raw, local_raw, dirs_exist_ok=True)
    return sum(1 for d in local_raw.iterdir() if d.is_dir() and not d.name.startswith("."))


def sync_processed_to_drive(
    local_processed: Path,
    drive_processed: Path,
    local_bench: Path | None = None,
    drive_bench: Path | None = None,
    archive_path: Path | None = None,
) -> None:
    """Sync validated M2 outputs and benchmark logs from local SSD back to Google Drive."""
    drive_processed.mkdir(parents=True, exist_ok=True)
    if shutil.which("rsync"):
        subprocess.run(
            [
                "rsync",
                "-rt",
                "--inplace",
                "--exclude=*.tmp",
                "--exclude=.*",
                f"{local_processed}/",
                f"{drive_processed}/",
            ],
            check=True,
        )
        if local_bench is not None and local_bench.is_dir() and drive_bench is not None:
            drive_bench.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "rsync",
                    "-rt",
                    "--inplace",
                    f"{local_bench}/",
                    f"{drive_bench}/",
                ],
                check=True,
            )
    else:
        shutil.copytree(local_processed, drive_processed, dirs_exist_ok=True)
        if local_bench is not None and local_bench.is_dir() and drive_bench is not None:
            shutil.copytree(local_bench, drive_bench, dirs_exist_ok=True)

    if archive_path is not None:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        local_tar = local_processed.parent / archive_path.name
        with tarfile.open(local_tar, "w:gz") as tar:
            tar.add(local_processed, arcname=local_processed.name)
        shutil.copy2(local_tar, archive_path)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Milestone 2 parser on Google Colab CPU using local SSD staging."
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
        help="Worker processes on Colab CPU (default: 2).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional pilot limit (e.g. 10 or 30).",
    )
    parser.add_argument(
        "--cold-benchmark",
        action="store_true",
        help="Disable resume cache to measure cold-start full benchmark on Colab CPU.",
    )
    args = parser.parse_args()

    if os.getenv("COLAB_GPU", "0") not in ("0", ""):
        raise SystemExit("Select CPU runtime on Google Colab for the course M2 benchmark.")

    owner = args.student_id
    project_root = Path(__file__).resolve().parents[1]
    manifest_path = args.drive_root / "m1-final-v3" / "manifests" / "papers.parquet"
    drive_raw = args.drive_root / "m1-team-v4" / owner / "main" / "full" / owner / "raw"
    drive_processed = args.drive_root / "m1-team-v4" / owner / "main" / "processed" / owner
    drive_bench = args.drive_root / "m1-team-v4" / owner / "main" / "benchmark_m2" / owner
    drive_archive = args.drive_root / "m1-team-v4" / owner / "main" / f"m2-processed-{owner}.tar.gz"

    if not drive_raw.is_dir():
        raise SystemExit(f"Raw shard directory not found on Drive: {drive_raw}")

    local_owner_root = args.ssd_root / owner
    local_raw = local_owner_root / "raw"
    local_processed = local_owner_root / "processed"
    local_bench = local_owner_root / "benchmark_m2"

    print(f"[1/4] Staging raw corpus for {owner} to local SSD: {local_raw} ...", flush=True)
    staged_count = stage_raw_to_ssd(drive_raw, local_raw)
    print(f"      Staged {staged_count} publication folders on SSD.", flush=True)

    print(f"[2/4] Running M2 parser (workers={args.workers}) ...", flush=True)
    summary = run_parsing_pipeline(
        input_dir=local_raw,
        output_dir=local_processed,
        manifest_path=manifest_path if manifest_path.is_file() else None,
        student_id=owner,
        members_config=project_root / "configs" / "members.csv",
        resume=not args.cold_benchmark,
        workers=args.workers,
        limit=args.limit,
        benchmark_dir=local_bench,
    )
    print(f"      Parse summary: {summary}", flush=True)

    print("[3/4] Validating processed outputs on SSD ...", flush=True)
    failures = []
    for pdir in sorted(local_processed.iterdir()):
        if not pdir.is_dir() or pdir.name.startswith("."):
            continue
        vres = validate_processed_paper(pdir)
        if not vres["valid"]:
            failures.append(vres)
    atomic_json(
        local_processed / f"validation_m2-{owner}.json",
        {"checked": summary["processed_publications"], "failed": len(failures), "failures": failures[:50]},
    )
    if failures:
        raise SystemExit(f"Validation failed on {len(failures)} publications: {failures[:3]}")

    print(f"[4/4] Syncing validated M2 outputs & bundle to Drive: {drive_processed} ...", flush=True)
    sync_processed_to_drive(
        local_processed=local_processed,
        drive_processed=drive_processed,
        local_bench=local_bench,
        drive_bench=drive_bench,
        archive_path=drive_archive if args.limit is None else None,
    )
    print(f"[DONE] Milestone 2 completed cleanly for {owner}!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
