"""Data loaders for Milestone 1 (references.json) and Milestone 2 (BibTeX + hierarchy)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from ..discovery import MemberRange, load_members, to_arxiv_id, to_dir_id
from ..exporter import _infer_element_kind, _parse_simple_bibtex
from .cleaning import extract_arxiv_id, extract_year, normalize_doi

_CITE_CMD_RE = re.compile(
    r"\\(?:no)?(?:foot|full|pare|text|auto|super|smart|vol|multi)?cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}"
)


@dataclass
class BibEntry:
    citation_key: str
    entry_type: str = "misc"
    title: str = ""
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    doi: str = ""
    journal: str = ""
    url: str = ""
    extracted_arxiv_id: str = ""


@dataclass
class CandidateRef:
    ref_arxiv_id: str
    title: str = ""
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    submission_date: str = ""
    s2_id: str = ""
    doi: str = ""
    venue: str = ""


@dataclass
class CitationContext:
    frequency: int = 0
    first_depth: int = 0
    section_titles: List[str] = field(default_factory=list)
    min_normalized_position: float = 1.0


@dataclass
class PaperMatchingData:
    arxiv_id: str
    owner_student_id: str
    bib_entries: List[BibEntry] = field(default_factory=list)
    references: List[CandidateRef] = field(default_factory=list)
    citation_contexts: Dict[str, CitationContext] = field(default_factory=dict)

    def ref_map(self) -> Dict[str, CandidateRef]:
        return {r.ref_arxiv_id: r for r in self.references}

    def bib_map(self) -> Dict[str, BibEntry]:
        return {b.citation_key: b for b in self.bib_entries}


def load_references(raw_paper_dir: Path) -> List[CandidateRef]:
    """Load and normalize candidate arXiv references from M1 references.json."""
    refs_file = raw_paper_dir / "references.json"
    if not refs_file.is_file():
        return []
    try:
        raw_refs = json.loads(refs_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw_refs, dict):
        return []

    seen: Dict[str, CandidateRef] = {}
    for ref_key, info in sorted(raw_refs.items()):
        if not isinstance(info, dict):
            continue
        ref_aid = to_arxiv_id(str(info.get("arxiv_id") or ref_key).strip())
        if not ref_aid:
            continue
        sub_date = str(info.get("submission_date") or "")
        year = extract_year(info.get("year"), sub_date)
        doi = normalize_doi(info.get("doi"))
        seen[ref_aid] = CandidateRef(
            ref_arxiv_id=ref_aid,
            title=str(info.get("title") or ""),
            authors=[str(a) for a in (info.get("authors") or []) if a],
            year=year,
            submission_date=sub_date,
            s2_id=str(info.get("s2_id") or ""),
            doi=doi,
            venue=str(info.get("venue") or ""),
        )
    return [seen[k] for k in sorted(seen)]


def load_bibtex_entries(proc_paper_dir: Path) -> List[BibEntry]:
    """Load deduplicated BibTeX entries from bibtex_entries.json or fallback refs.bib."""
    bib_json = proc_paper_dir / "bibtex_entries.json"
    bib_raw = proc_paper_dir / "refs.bib"
    parsed: List[Dict[str, Any]] = []

    if bib_json.is_file():
        try:
            loaded = json.loads(bib_json.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                parsed = loaded
        except Exception:
            parsed = []

    if not parsed and bib_raw.is_file():
        bib_text = bib_raw.read_text(encoding="utf-8", errors="replace")
        parsed = _parse_simple_bibtex(bib_text)

    entries: List[BibEntry] = []
    seen_keys = set()
    for item in parsed:
        if not isinstance(item, dict):
            continue
        key = str(item.get("citation_key") or "").strip()
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        title = str(item.get("title") or "")
        doi = normalize_doi(item.get("doi"))
        journal = str(item.get("journal") or "")
        url = str(item.get("url") or "")
        eprint = str(item.get("eprint") or "")
        explicit_arxiv = str(item.get("arxiv_id") or "")
        arxiv_hint = extract_arxiv_id(explicit_arxiv, eprint, url, journal, doi, title)
        entries.append(
            BibEntry(
                citation_key=key,
                entry_type=str(item.get("entry_type") or "misc").lower(),
                title=title,
                authors=[str(a) for a in (item.get("authors") or []) if a],
                year=extract_year(item.get("year")),
                doi=doi,
                journal=journal,
                url=url,
                extracted_arxiv_id=arxiv_hint,
            )
        )
    return entries


def _compute_contexts_from_hierarchy(hier_file: Path) -> Dict[str, CitationContext]:
    """Fallback: compute citation_contexts directly from M2 hierarchy.json."""
    if not hier_file.is_file():
        return {}
    try:
        hdata = json.loads(hier_file.read_text(encoding="utf-8"))
    except Exception:
        return {}

    elements: Dict[str, str] = hdata.get("elements") or {}
    hierarchy: Dict[str, Dict[str, str]] = hdata.get("hierarchy") or {}
    ekinds: Optional[Dict[str, str]] = hdata.get("element_kinds")

    # Select latest non-empty version
    numeric_vers = [int(v) for v in hierarchy if str(v).isdigit() and hierarchy.get(str(v))]
    if not numeric_vers:
        return {}
    latest_ver = str(max(numeric_vers))
    parent_map = hierarchy[latest_ver]

    # Identify leaf nodes in insertion order
    parents_set = set(parent_map.values())
    leaf_nodes = [eid for eid in parent_map if eid not in parents_set]
    total_leaves = max(1, len(leaf_nodes))
    leaf_pos = {eid: idx / total_leaves for idx, eid in enumerate(leaf_nodes)}

    def _depth_and_sections(eid: str) -> Tuple[int, List[str]]:
        depth = 0
        sections: List[str] = []
        curr = eid
        visited = set()
        while curr in parent_map and curr not in visited:
            visited.add(curr)
            parent = parent_map[curr]
            if not parent or parent == curr:
                break
            depth += 1
            pkind = _infer_element_kind(parent, ekinds)
            if pkind in {"chapter", "section", "subsection", "subsubsection"}:
                sec_text = str(elements.get(parent) or "").strip()
                if sec_text:
                    sections.append(sec_text)
            curr = parent
        sections.reverse()
        return depth, sections

    contexts: Dict[str, CitationContext] = {}
    for eid in parent_map:
        text = str(elements.get(eid) or "")
        if "\\cite" not in text and "cite{" not in text:
            continue
        depth, sections = _depth_and_sections(eid)
        norm_pos = leaf_pos.get(eid, 1.0)
        for match in _CITE_CMD_RE.finditer(text):
            for raw_key in match.group(1).split(","):
                ckey = raw_key.strip()
                if not ckey:
                    continue
                ctx = contexts.get(ckey)
                if ctx is None:
                    contexts[ckey] = CitationContext(
                        frequency=1,
                        first_depth=depth,
                        section_titles=list(sections),
                        min_normalized_position=norm_pos,
                    )
                else:
                    ctx.frequency += 1
                    if norm_pos < ctx.min_normalized_position:
                        ctx.min_normalized_position = norm_pos
                        ctx.first_depth = depth
                    for sec in sections:
                        if sec not in ctx.section_titles:
                            ctx.section_titles.append(sec)
    return contexts


def load_citation_contexts(proc_paper_dir: Path) -> Dict[str, CitationContext]:
    """Load citation_contexts from parse_status.json, falling back to hierarchy.json."""
    status_file = proc_paper_dir / "parse_status.json"
    if status_file.is_file():
        try:
            status = json.loads(status_file.read_text(encoding="utf-8"))
            raw_ctx = status.get("citation_contexts")
            if isinstance(raw_ctx, dict) and raw_ctx:
                out: Dict[str, CitationContext] = {}
                for ckey, info in raw_ctx.items():
                    if not isinstance(info, dict):
                        continue
                    out[str(ckey)] = CitationContext(
                        frequency=int(info.get("frequency") or 0),
                        first_depth=int(info.get("first_depth") or 0),
                        section_titles=[str(s) for s in (info.get("section_titles") or []) if s],
                        min_normalized_position=float(
                            info.get("min_normalized_position")
                            if info.get("min_normalized_position") is not None
                            else 1.0
                        ),
                    )
                return out
        except Exception:
            pass
    return _compute_contexts_from_hierarchy(proc_paper_dir / "hierarchy.json")


DirOrByStudent = Union[Path, Dict[str, Path]]


def _find_paper_dir(
    base_dir: DirOrByStudent,
    arxiv_id: str,
    owner: Optional[str] = None,
) -> Optional[Path]:
    root = base_dir.get(owner) if isinstance(base_dir, dict) and owner is not None else (
        None if isinstance(base_dir, dict) else base_dir
    )
    if root is None:
        return None
    cand = root / to_dir_id(arxiv_id)
    if cand.is_dir():
        return cand
    cand2 = root / arxiv_id
    if cand2.is_dir():
        return cand2
    return None


def _iter_processed_entries(
    processed_dir: DirOrByStudent,
    members: List[MemberRange],
) -> Iterable[Tuple[str, str, Path]]:
    """Yield (arxiv_id, owner_student_id, proc_paper_dir) from flat Path or per-student dict."""
    if isinstance(processed_dir, dict):
        member_by_id = {m.student_id: m for m in members}
        for owner in sorted(processed_dir):
            if owner not in member_by_id:
                continue
            member = member_by_id[owner]
            root = processed_dir[owner]
            if not root.is_dir():
                continue
            for entry in sorted(root.iterdir(), key=lambda p: p.name):
                if not entry.is_dir():
                    continue
                aid = to_arxiv_id(entry.name)
                if member.contains(aid):
                    yield aid, owner, entry
        return

    if not processed_dir.is_dir():
        return
    for entry in sorted(processed_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        aid = to_arxiv_id(entry.name)
        owner = _owner_for_id(aid, members)
        if owner is not None:
            yield aid, owner, entry


def _owner_for_id(arxiv_id: str, members: List[MemberRange]) -> Optional[str]:
    for m in members:
        if m.contains(arxiv_id):
            return m.student_id
    return None


def iter_matching_papers(
    raw_dir: DirOrByStudent,
    processed_dir: DirOrByStudent,
    members_config: Path = Path("configs/members.csv"),
    student_id: Optional[str] = None,
    allowed_arxiv_ids: Optional[set[str]] = None,
) -> Iterable[PaperMatchingData]:
    """Yield PaperMatchingData for all papers present in processed_dir (and raw_dir)."""
    members = load_members(members_config)
    if student_id is not None:
        members = [m for m in members if m.student_id == str(student_id)]
        if not members:
            raise ValueError(f"Unknown student_id: {student_id}")

    for aid, owner, entry in _iter_processed_entries(processed_dir, members):
        if allowed_arxiv_ids is not None and aid not in allowed_arxiv_ids:
            continue
        bib_entries = load_bibtex_entries(entry)
        raw_paper_dir = _find_paper_dir(raw_dir, aid, owner=owner)
        references = load_references(raw_paper_dir) if raw_paper_dir is not None else []
        contexts = load_citation_contexts(entry)
        yield PaperMatchingData(
            arxiv_id=aid,
            owner_student_id=owner,
            bib_entries=bib_entries,
            references=references,
            citation_contexts=contexts,
        )


def generate_candidate_pairs(paper: PaperMatchingData) -> List[Tuple[str, str, str]]:
    """Return the full m x n candidate space (arxiv_id, citation_key, ref_arxiv_id)."""
    pairs: List[Tuple[str, str, str]] = []
    for bib in paper.bib_entries:
        for ref in paper.references:
            pairs.append((paper.arxiv_id, bib.citation_key, ref.ref_arxiv_id))
    return pairs
