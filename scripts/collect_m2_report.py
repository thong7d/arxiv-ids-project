"""Collect sanitized Milestone 2 parsing statistics into an artifact snapshot for Jupyter Book."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ids_arxiv.m1_report import OWNERS
from ids_arxiv.parser.m2_report import load_m2_snapshot, make_m2_snapshot, summarize_owner_processed
from ids_arxiv.storage import atomic_json


def collect_m2(drive_root: Path | None = None, local_processed: Path | None = None) -> Dict:
    owner_summaries = {}
    for owner in OWNERS:
        if drive_root is not None:
            pdir = drive_root / "m1-team-v4" / owner / "main" / "processed" / owner
        elif local_processed is not None:
            cand_sub = local_processed / owner
            pdir = cand_sub if cand_sub.is_dir() else local_processed
        else:
            pdir = Path("data/processed") / owner
        owner_summaries[owner] = summarize_owner_processed(owner, pdir)
    return make_m2_snapshot(owner_summaries)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect sanitized Milestone 2 report snapshot for book/ch2_parsing.md."
    )
    parser.add_argument(
        "--drive-root",
        type=Path,
        default=None,
        help="Mounted shared Google Drive root (e.g. /content/drive/MyDrive/IDS_Nhom13_Corpus_Backup).",
    )
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Local processed directory (if collecting outside Drive).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("artifacts/m2-report/snapshot.json"),
        help="Target path for M2 report snapshot JSON.",
    )
    args = parser.parse_args()

    snapshot = collect_m2(drive_root=args.drive_root, local_processed=args.processed_dir)
    atomic_json(args.output, snapshot)
    load_m2_snapshot(args.output)
    print(f"[OK] Saved M2 report snapshot to: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
