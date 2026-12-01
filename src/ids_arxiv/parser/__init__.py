"""Milestone 2: Hierarchical LaTeX parsing, math normalization, and two-level deduplication."""

from typing import Any

PARSER_VERSION = "1.0.0"

__all__ = ["PARSER_VERSION", "parse_publication", "run_parsing_pipeline"]


def __getattr__(name: str) -> Any:
    if name in ("parse_publication", "run_parsing_pipeline"):
        from . import runner

        return getattr(runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
