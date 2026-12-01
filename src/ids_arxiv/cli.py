import sys
from pathlib import Path
from typing import Optional

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import typer
from rich.console import Console
from rich.table import Table

from .benchmark import BenchmarkSession, summarize_sessions
from .discovery import discover_publications, load_members
from .storage import atomic_json, sha256_file
from .validator import (
    validate_parquet_tables,
    validate_processed_paper,
    validate_raw_paper,
)

app = typer.Typer(
    name="ids-arxiv",
    help="arXiv Scraping, Hierarchical Parsing, and Reference Matching Pipeline (Group 13 - HCMUS)",
    add_completion=False,
)
console = Console()


@app.command()
def discover(
    config: Path = typer.Option(
        Path("configs/members.csv"),
        "--config",
        "-c",
        help="Path to members.csv configuration file.",
    ),
    output: Path = typer.Option(
        Path("data/manifests/papers.parquet"),
        "--output",
        "-o",
        help="Output path for paper manifest.",
    ),
):
    """Discover paper ID ranges, check for non-overlapping constraints, and generate manifest."""
    console.print(f"[bold cyan]Reading members config from {config}...[/bold cyan]")
    try:
        members = load_members(config)
        console.print(
            f"[green][OK] Successfully loaded and validated {len(members)} member ranges.[/green]"
        )

        table = Table(title="Group 13 Assigned arXiv Ranges")
        table.add_column("Student ID", style="cyan")
        table.add_column("Name", style="magenta")
        table.add_column("Start ID", style="green")
        table.add_column("End ID", style="green")

        for m in members:
            table.add_row(m.student_id, m.name, m.start_id, m.end_id)
        console.print(table)

        with BenchmarkSession(
            output.parent.parent / "benchmark", campaign=output.parent.parent.name
        ) as measured:
            manifest_df = discover_publications(
                members, output.parent / "discovery", events=measured.event
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(".tmp")
        manifest_df.to_parquet(temporary, index=False)
        temporary.replace(output)
        atomic_json(
            output.with_suffix(".json"),
            {
                "verified_discovery": True,
                "manifest_sha256": sha256_file(output),
                "count": len(manifest_df),
                "by_owner": {
                    str(k): int(v)
                    for k, v in manifest_df.groupby("owner_student_id").size().items()
                },
            },
        )
        console.print(
            f"[bold green][OK] Manifest generated with {len(manifest_df)} total records at {output}[/bold green]"
        )

    except Exception as e:
        console.print(f"[bold red]Discovery Error:[/bold red] {e}")
        raise typer.Exit(code=1)


@app.command()
def validate(
    stage: str = typer.Option(
        ...,
        "--stage",
        "-s",
        help="Validation stage: 'raw', 'processed', or 'hf'.",
    ),
    path: Path = typer.Option(
        Path("data/raw"),
        "--path",
        "-p",
        help="Path to directory being validated.",
    ),
    student_id: Optional[str] = typer.Option(
        None,
        "--student-id",
        help="Optional student ID for range isolation check (for 'hf' stage).",
    ),
    config: Path = typer.Option(
        Path("configs/members.csv"),
        "--config",
        help="Path to members.csv config.",
    ),
):
    """Validate data schemas and constraints across raw, processed, and parquet stages."""
    console.print(f"[bold cyan]Running validation for stage: '{stage}' on {path}...[/bold cyan]")

    if stage == "raw":
        import re

        paper_dirs = (
            [d for d in path.iterdir() if d.is_dir() and re.match(r"^\d{4}[-_]\d+", d.name)]
            if path.exists()
            else []
        )
        if not paper_dirs:
            console.print("[yellow]No paper directories found in path.[/yellow]")
            raise typer.Exit(code=1)

        all_valid = True
        for pdir in paper_dirs:
            res = validate_raw_paper(pdir)
            if not res["valid"]:
                all_valid = False
                console.print(f"[red][FAIL] {pdir.name}: {res['errors']}[/red]")
            else:
                console.print(f"[green][OK] {pdir.name}: valid[/green]")

        if not all_valid:
            raise typer.Exit(code=1)

    elif stage == "processed":
        paper_dirs = (
            [
                d
                for d in path.iterdir()
                if d.is_dir() and not d.name.startswith(".") and d.name != "benchmark_m2"
            ]
            if path.exists()
            else []
        )
        if not paper_dirs:
            console.print("[yellow]No paper directories found in path.[/yellow]")
            return

        all_valid = True
        for pdir in paper_dirs:
            res = validate_processed_paper(pdir)
            if not res["valid"]:
                all_valid = False
                console.print(f"[red][FAIL] {pdir.name}: {res['errors']}[/red]")
            else:
                console.print(f"[green][OK] {pdir.name}: valid[/green]")

        if not all_valid:
            raise typer.Exit(code=1)

    elif stage == "hf":
        res = validate_parquet_tables(path, student_id=student_id, members_config=config)
        if not res["valid"]:
            console.print(f"[red][FAIL] Parquet export invalid:[/red] {res}")
            raise typer.Exit(code=1)
        console.print(
            "[bold green][OK] All 6 Parquet tables conform to course schemas.[/bold green]"
        )
    else:
        console.print(f"[red]Unknown stage '{stage}'. Choose 'raw', 'processed', or 'hf'.[/red]")
        raise typer.Exit(code=1)


@app.command()
def crawl(
    manifest: Path = typer.Option(
        Path("data/manifests/papers.parquet"),
        "--manifest",
        "-m",
        help="Path to papers manifest.",
    ),
    output: Path = typer.Option(
        Path("data/raw"),
        "--output",
        "-o",
        help="Output directory for raw corpus.",
    ),
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        "-l",
        help="Limit number of papers to crawl.",
    ),
    pilot: bool = typer.Option(
        False,
        "--pilot",
        help="Run pilot crawl (10 papers per member = 30 total).",
    ),
    config: Path = typer.Option(
        Path("configs/members.csv"),
        "--config",
        help="Path to members.csv config.",
    ),
    resume: bool = typer.Option(
        True,
        "--resume/--no-resume",
        help="Resume from previous checkpoint.",
    ),
    student_id: Optional[str] = typer.Option(
        None,
        "--student-id",
        help="Filter crawl to papers owned by a specific student ID.",
    ),
):
    """Crawl full-text LaTeX sources and reference metadata (Milestone 1)."""
    from .crawler import run_crawling_pipeline

    run_crawling_pipeline(
        manifest_path=manifest,
        output_dir=output,
        limit=limit,
        pilot_mode=pilot,
        members_config=config,
        resume=resume,
        student_id=student_id,
    )


@app.command()
def parse(
    input_dir: Path = typer.Option(
        Path("data/raw"),
        "--input",
        "-i",
        help="Input raw corpus directory.",
    ),
    output_dir: Path = typer.Option(
        Path("data/processed"),
        "--output",
        "-o",
        help="Output directory for processed hierarchy and bibtex.",
    ),
    manifest: Optional[Path] = typer.Option(
        None,
        "--manifest",
        "-m",
        help="Optional papers.parquet manifest to enforce exact publication coverage.",
    ),
    student_id: Optional[str] = typer.Option(
        None,
        "--student-id",
        help="Optional student ID (MSSV) to filter publications to that member's range.",
    ),
    config: Path = typer.Option(
        Path("configs/members.csv"),
        "--config",
        help="Path to members.csv configuration file.",
    ),
    workers: int = typer.Option(
        1,
        "--workers",
        "-w",
        min=1,
        max=16,
        help="Number of worker processes (use 2 on Google Colab CPU).",
    ),
    paper_timeout: float = typer.Option(
        60.0,
        "--paper-timeout",
        min=5.0,
        help="Per-paper timeout in seconds when running with multiple workers.",
    ),
    limit: Optional[int] = typer.Option(
        None,
        "--limit",
        "-l",
        help="Optional limit on number of publications to parse (pilot/debug).",
    ),
    resume: bool = typer.Option(
        True,
        "--resume/--no-resume",
        help="Skip publications whose processed output matches current parser & input fingerprint.",
    ),
):
    """Parse hierarchical structure, normalize math, and deduplicate (Milestone 2)."""
    from .parser import run_parsing_pipeline

    summary = run_parsing_pipeline(
        input_dir=input_dir,
        output_dir=output_dir,
        manifest_path=manifest,
        student_id=student_id,
        members_config=config,
        resume=resume,
        workers=workers,
        paper_timeout=paper_timeout,
        limit=limit,
    )
    console.print(
        f"[bold green][OK] Parsed {summary['processed_publications']}/{summary['total_publications']} "
        f"publications into {output_dir}[/bold green]"
    )
    console.print(summary)


@app.command()
def label(
    input_dir: Path = typer.Option(
        Path("data/processed"),
        "--input",
        "-i",
        help="Input processed corpus directory.",
    ),
):
    """Generate ground truth labels (Milestone 3)."""
    console.print("[bold cyan]Label command placeholder (Phase 5 implementation)[/bold cyan]")


@app.command()
def train(
    config: Path = typer.Option(
        Path("configs/model.yaml"),
        "--config",
        help="Model config path.",
    ),
):
    """Train matching models and evaluate MRR (Milestone 3)."""
    console.print("[bold cyan]Train command placeholder (Phase 6 implementation)[/bold cyan]")


@app.command()
def export(
    student_id: str = typer.Option(
        ...,
        "--student-id",
        help="Student ID to export assigned range for Hugging Face upload.",
    ),
    raw_dir: Path = typer.Option(
        Path("data/raw"),
        "--raw-dir",
        help="Input raw corpus directory.",
    ),
    processed_dir: Optional[Path] = typer.Option(
        None,
        "--processed-dir",
        help="Optional processed M2 directory (hierarchy.json + refs.bib).",
    ),
    predictions_path: Optional[Path] = typer.Option(
        None,
        "--predictions",
        help="Optional predictions Parquet path from M3.",
    ),
    output_dir: Path = typer.Option(
        Path("exports"),
        "--output",
        "-o",
        help="Target export directory.",
    ),
    config: Path = typer.Option(
        Path("configs/members.csv"),
        "--config",
        help="Path to members.csv config.",
    ),
):
    """Export the 6 sharded Parquet tables and Dataset Card for Hugging Face."""
    from .exporter import export_student_dataset

    target = output_dir / student_id if output_dir.name == "exports" else output_dir
    summary = export_student_dataset(
        student_id=student_id,
        raw_dir=raw_dir,
        output_dir=target,
        processed_dir=processed_dir,
        predictions_path=predictions_path,
        members_config=config,
    )
    check = validate_parquet_tables(target, student_id=student_id, members_config=config)
    if not check["valid"]:
        console.print(f"[bold red][FAIL] Export validation failed:[/bold red] {check}")
        raise typer.Exit(code=1)
    console.print(f"[bold green][OK] Exported {student_id} to {target}:[/bold green] {summary['tables']}")


@app.command()
def benchmark(
    stage: str = typer.Option(
        ...,
        "--stage",
        "-s",
        help="Benchmark stage: 'crawl' or 'parse'.",
    ),
    manifest: Path = typer.Option(Path("data/manifests/papers.parquet"), "--manifest"),
    input_dir: Path = typer.Option(Path("data/raw"), "--input", "-i"),
    output: Path = typer.Option(Path("data/benchmark-full/raw"), "--output"),
    config: Path = typer.Option(Path("configs/members.csv"), "--config"),
    student_id: Optional[str] = typer.Option(None, "--student-id"),
    workers: int = typer.Option(2, "--workers", min=1, max=16),
    max_hours: float = typer.Option(10.0, "--max-hours", min=0.1, max=11.0),
    summary_only: bool = typer.Option(False, "--summary-only"),
):
    """Run performance benchmarking for Google Colab CPU report."""
    import os

    if stage == "parse":
        from .parser import run_parsing_pipeline

        bdir = output.parent / "benchmark_m2"
        if summary_only:
            result = summarize_sessions(bdir)
            atomic_json(output.parent / "benchmark_m2_summary.json", result)
            console.print(result)
            return
        if not (Path("/content").is_dir() and os.getenv("COLAB_RELEASE_TAG")):
            raise typer.BadParameter("Final benchmark must run on Google Colab CPU")
        summary = run_parsing_pipeline(
            input_dir=input_dir,
            output_dir=output,
            manifest_path=manifest if manifest.is_file() else None,
            student_id=student_id,
            members_config=config,
            resume=False,
            workers=workers,
            benchmark_dir=bdir,
        )
        atomic_json(output.parent / "benchmark_m2_summary.json", summary)
        console.print(summary)
        return

    from .crawler.runner import run_crawling_pipeline

    if stage != "crawl":
        raise typer.BadParameter("Stage must be 'crawl' or 'parse'")
    if summary_only:
        result = summarize_sessions(output.parent / "benchmark")
        atomic_json(output.parent / "benchmark_summary.json", result)
        console.print(result)
        return
    if not (Path("/content").is_dir() and os.getenv("COLAB_RELEASE_TAG")):
        raise typer.BadParameter("Final benchmark must run on Google Colab CPU")
    import json

    evidence_path = manifest.with_suffix(".json")
    if not evidence_path.exists():
        raise typer.BadParameter("Run verified discovery; legacy manifests are not accepted")
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    if evidence.get("manifest_sha256") != sha256_file(manifest) or not evidence.get(
        "verified_discovery"
    ):
        raise typer.BadParameter("Manifest checksum/provenance mismatch")
    run_crawling_pipeline(manifest, output, members_config=config, max_seconds=max_hours * 3600)
    atomic_json(
        output.parent / "benchmark_summary.json", summarize_sessions(output.parent / "benchmark")
    )


if __name__ == "__main__":
    app()
