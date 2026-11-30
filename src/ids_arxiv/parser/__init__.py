"""Milestone 2: Hierarchical LaTeX parsing, math normalization, and two-level deduplication."""

from .runner import PARSER_VERSION, parse_publication, run_parsing_pipeline

__all__ = ["PARSER_VERSION", "parse_publication", "run_parsing_pipeline"]
