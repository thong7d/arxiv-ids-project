"""Isolated child worker process for Milestone 2 per-paper timeout enforcement."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from ..isolation import serve
from .runner import parse_publication


def handle(request: Dict[str, Any]) -> Dict[str, Any]:
    if request.get("action") == "parse":
        return parse_publication(
            raw_paper_dir=Path(request["raw_dir"]),
            out_paper_dir=Path(request["out_dir"]),
            resume=bool(request.get("resume", True)),
        )
    raise ValueError(f"Unsupported parser worker action: {request.get('action')!r}")


if __name__ == "__main__":
    serve(handle)
