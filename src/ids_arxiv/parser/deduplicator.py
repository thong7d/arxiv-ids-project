"""Two-level deduplication:
1. Reference-level deduplication with Field Unionization & per-version citation key mapping.
2. Full-text & bottom-up Merkle subtree deduplication across versions `v1..vN`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from rapidfuzz import fuzz

from .bib_extractor import RawBibEntry

KIND_TO_CODE: Dict[str, str] = {
    "document": "doc",
    "chapter": "chap",
    "section": "sec",
    "subsection": "subsec",
    "subsubsection": "subsubsec",
    "paragraph": "par",
    "list": "list",
    "item": "item",
    "sentence": "sent",
    "formula": "eq",
    "figure": "fig",
}

TIER_PRIORITY = {"bib": 3, "bibitem": 2, "manual_ref_section": 1}

PART_MARKER_RE = re.compile(
    r"\b(?:part|vol(?:ume)?|paper)\s*(?:[ivx]+|\d+|[a-c])\b|\b[ivx]{2,4}\s*$",
    re.I,
)


def _norm_title(title: str) -> str:
    if not title:
        return ""
    lowered = title.lower()
    lowered = re.sub(r"[^a-z0-9\s]", " ", lowered)
    return " ".join(lowered.split())


def _extract_part_marker(title: str) -> str:
    m = PART_MARKER_RE.search(title or "")
    return " ".join(m.group(0).lower().split()) if m else ""


def _first_author_surname(authors: List[str]) -> str:
    if not authors:
        return ""
    first = authors[0].strip()
    if not first:
        return ""
    tokens = [re.sub(r"[^a-z]", "", t.lower()) for t in first.split()]
    tokens = [t for t in tokens if t]
    return tokens[-1] if tokens else ""


def _non_arxiv_doi(doi: str) -> str:
    if not doi:
        return ""
    d = doi.lower().strip()
    if d.startswith("10.48550/arxiv."):
        return ""
    return d


def _entries_conflict(a: RawBibEntry, b: RawBibEntry) -> bool:
    """Return True if two entries definitely represent distinct publications."""
    doi_a = _non_arxiv_doi(a.doi)
    doi_b = _non_arxiv_doi(b.doi)
    if doi_a and doi_b and doi_a != doi_b:
        return True
    if a.arxiv_id and b.arxiv_id and a.arxiv_id.lower() != b.arxiv_id.lower():
        return True
    part_a = _extract_part_marker(a.title)
    part_b = _extract_part_marker(b.title)
    if part_a != part_b and (part_a or part_b):
        # Prevent merging "Title - Part I" with "Title - Part II" unless identical non-arXiv DOI
        if not (doi_a and doi_a == doi_b):
            return True
    return False


def _entries_exact_match(a: RawBibEntry, b: RawBibEntry) -> bool:
    """Deterministic exact identifier or exact normalized title+author+year match."""
    if _entries_conflict(a, b):
        return False
    if a.doi and b.doi and a.doi.lower().strip() == b.doi.lower().strip():
        return True
    if a.arxiv_id and b.arxiv_id and a.arxiv_id.lower().strip() == b.arxiv_id.lower().strip():
        return True

    nt_a = _norm_title(a.title)
    nt_b = _norm_title(b.title)
    if len(nt_a) >= 12 and nt_a == nt_b:
        sur_a = _first_author_surname(a.authors)
        sur_b = _first_author_surname(b.authors)
        if sur_a and sur_b and sur_a != sur_b:
            return False
        if a.year is not None and b.year is not None and abs(a.year - b.year) > 1:
            return False
        return True
    return False


def _ver_int(ver_str: str) -> int:
    m = re.search(r"\d+", str(ver_str))
    return int(m.group(0)) if m else 0


def _merge_cluster(cluster: List[RawBibEntry], used_canonical_keys: Set[str]) -> Tuple[Dict[str, Any], str]:
    """Unionize all fields across `cluster` and choose a collision-free `canonical_key`."""
    # Sort earliest version first for canonical key selection
    by_earliest = sorted(cluster, key=lambda e: (_ver_int(e.version), -TIER_PRIORITY.get(e.source_tier, 0)))
    base_key = re.sub(r"\s+", "_", by_earliest[0].citation_key.strip()) or "ref"
    canonical_key = base_key
    if canonical_key in used_canonical_keys:
        ver_tag = by_earliest[0].version
        cand = f"{base_key}_v{ver_tag}"
        idx = 2
        while cand in used_canonical_keys:
            cand = f"{base_key}_v{ver_tag}_{idx}"
            idx += 1
        canonical_key = cand
    used_canonical_keys.add(canonical_key)

    # Sort highest quality first (tier: bib > bibitem > manual, then newer version wins edits)
    by_quality = sorted(
        cluster,
        key=lambda e: (TIER_PRIORITY.get(e.source_tier, 0), _ver_int(e.version)),
        reverse=True,
    )

    entry_type = "misc"
    for item in by_quality:
        if item.entry_type and item.entry_type != "misc":
            entry_type = item.entry_type
            break

    title = next((item.title for item in by_quality if item.title), "")
    # Prefer the most complete author list from the highest-tier source
    authors: List[str] = []
    best_author_tier = -1
    for item in by_quality:
        t_prio = TIER_PRIORITY.get(item.source_tier, 0)
        if item.authors and (t_prio > best_author_tier or (t_prio == best_author_tier and len(item.authors) > len(authors))):
            authors = list(item.authors)
            best_author_tier = t_prio

    year = next((item.year for item in by_quality if item.year is not None), None)
    # Prefer non-arXiv journal DOI if available, otherwise any DOI
    doi = next((item.doi for item in by_quality if _non_arxiv_doi(item.doi)), "") or next(
        (item.doi for item in by_quality if item.doi), ""
    )
    journal = next((item.journal for item in by_quality if item.journal), "")
    url = next((item.url for item in by_quality if item.url), "")
    best_tier = by_quality[0].source_tier

    aliases: List[str] = []
    for item in by_earliest:
        if item.citation_key not in aliases:
            aliases.append(item.citation_key)

    merged = {
        "citation_key": canonical_key,
        "entry_type": entry_type,
        "title": title,
        "authors": authors,
        "year": year,
        "doi": doi,
        "journal": journal,
        "url": url,
        "raw_key_aliases": aliases,
        "source_tier": best_tier,
    }
    return merged, canonical_key


def deduplicate_references(
    raw_entries: List[RawBibEntry],
) -> Tuple[List[Dict[str, Any]], Dict[Tuple[str, str], str], Dict[str, str], Dict[str, Any]]:
    """Cluster duplicate references, unionize fields, and build `(version, old_key) -> canonical_key`."""
    if not raw_entries:
        return [], {}, {}, {"raw_bib_count": 0, "dedup_bib_count": 0, "merged_clusters_count": 0}

    clusters: List[List[RawBibEntry]] = []

    # Pass 1: Exact identifier / exact normalized title+author+year clustering
    for entry in raw_entries:
        matched_idx: Optional[int] = None
        for idx, cluster in enumerate(clusters):
            # Also merge identical (version, citation_key) duplicates inside the same version if non-conflicting
            rep = cluster[0]
            if _entries_exact_match(entry, rep):
                matched_idx = idx
                break
            if (
                entry.citation_key == rep.citation_key
                and not _entries_conflict(entry, rep)
                and (not entry.title or not rep.title or fuzz.token_sort_ratio(_norm_title(entry.title), _norm_title(rep.title)) >= 85)
            ):
                matched_idx = idx
                break
        if matched_idx is not None:
            clusters[matched_idx].append(entry)
        else:
            clusters.append([entry])

    # Pass 2: High-precision unambiguous fuzzy title match (>= 95 + author surname + year <= 1 + margin >= 4)
    merged_flags = [False] * len(clusters)
    final_clusters: List[List[RawBibEntry]] = []
    for i, c1 in enumerate(clusters):
        if merged_flags[i]:
            continue
        group = list(c1)
        rep1 = c1[0]
        nt1 = _norm_title(rep1.title)
        sur1 = _first_author_surname(rep1.authors)
        if len(nt1) >= 20 and sur1:
            candidates: List[Tuple[float, int]] = []
            for j in range(i + 1, len(clusters)):
                if merged_flags[j]:
                    continue
                rep2 = clusters[j][0]
                if _entries_conflict(rep1, rep2):
                    continue
                sur2 = _first_author_surname(rep2.authors)
                if not sur2 or sur1 != sur2:
                    continue
                if rep1.year is not None and rep2.year is not None and abs(rep1.year - rep2.year) > 1:
                    continue
                nt2 = _norm_title(rep2.title)
                if len(nt2) < 20:
                    continue
                sim = float(fuzz.token_sort_ratio(nt1, nt2))
                candidates.append((sim, j))
            candidates.sort(reverse=True)
            if candidates and candidates[0][0] >= 95.0:
                second_best = candidates[1][0] if len(candidates) > 1 else 0.0
                if candidates[0][0] - second_best >= 4.0 or second_best >= 98.0:
                    best_j = candidates[0][1]
                    group.extend(clusters[best_j])
                    merged_flags[best_j] = True
        final_clusters.append(group)

    used_keys: Set[str] = set()
    canonical_entries: List[Dict[str, Any]] = []
    ver_key_map: Dict[Tuple[str, str], str] = {}
    fallback_key_map: Dict[str, str] = {}
    merged_clusters_count = 0

    for cluster in final_clusters:
        if len({e.citation_key for e in cluster}) > 1 or len(cluster) > 1:
            merged_clusters_count += 1
        merged_dict, can_key = _merge_cluster(cluster, used_keys)
        canonical_entries.append(merged_dict)
        for member_entry in cluster:
            ver_key_map[(str(member_entry.version), member_entry.citation_key)] = can_key
            fallback_key_map.setdefault(member_entry.citation_key, can_key)

    stats = {
        "raw_bib_count": len(raw_entries),
        "dedup_bib_count": len(canonical_entries),
        "merged_clusters_count": merged_clusters_count,
    }
    return canonical_entries, ver_key_map, fallback_key_map, stats


def _escape_bib_value(val: str) -> str:
    return val.replace("\\", "\\\\") if False else val.strip()


def format_bibtex(canonical_entries: List[Dict[str, Any]]) -> str:
    """Serialize deduplicated `canonical_entries` into clean, standard `refs.bib` content."""
    if not canonical_entries:
        return ""
    blocks: List[str] = []
    for entry in canonical_entries:
        etype = entry.get("entry_type") or "misc"
        key = entry["citation_key"]
        lines = [f"@{etype}{{{key},"]
        if entry.get("author") or entry.get("authors"):
            authors_list = entry.get("authors") or []
            if authors_list:
                lines.append(f"  author = {{{' and '.join(_escape_bib_value(a) for a in authors_list)}}},")
        if entry.get("title"):
            lines.append(f"  title = {{{_escape_bib_value(entry['title'])}}},")
        if entry.get("journal"):
            field_name = "booktitle" if etype == "inproceedings" else "journal"
            lines.append(f"  {field_name} = {{{_escape_bib_value(entry['journal'])}}},")
        if entry.get("year") is not None:
            lines.append(f"  year = {{{entry['year']}}},")
        if entry.get("doi"):
            lines.append(f"  doi = {{{_escape_bib_value(entry['doi'])}}},")
        if entry.get("url"):
            lines.append(f"  url = {{{_escape_bib_value(entry['url'])}}},")
        if lines[-1].endswith(","):
            lines[-1] = lines[-1][:-1]
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# Level 2: Full-Text & Merkle Subtree Deduplication Across Versions
# ---------------------------------------------------------------------------


@dataclass
class DraftNode:
    """In-memory hierarchy node for a single version before cross-version ID assignment."""

    kind: str
    content: str
    children: List["DraftNode"] = field(default_factory=list)
    cited_keys: List[str] = field(default_factory=list)
    base_hash: str = ""
    element_id: str = ""


def _compute_base_hash(node: DraftNode) -> str:
    """Compute deterministic 12-hex-char SHA-256 content/Merkle hash bottom-up."""
    for child in node.children:
        _compute_base_hash(child)

    code = KIND_TO_CODE.get(node.kind, "sent")
    if node.kind in {"list", "item"}:
        # Merkle hash over container label + ordered child hashes
        child_sig = ",".join(c.base_hash for c in node.children)
        payload = f"{code}:{node.content}|{child_sig}"
    else:
        payload = f"{code}:{node.content}"

    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    node.base_hash = digest
    return digest


def deduplicate_hierarchy_trees(
    dir_id: str,
    version_roots: Dict[str, Optional[DraftNode]],
    version_states: Dict[str, str],
    known_bib_keys: Set[str],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Assign deduplicated `element_id`s across all versions and compute `citation_contexts`."""
    elements: Dict[str, str] = {}
    element_kinds: Dict[str, str] = {}
    hierarchy: Dict[str, Dict[str, str]] = {}

    raw_element_count = 0
    counts_by_kind: Dict[str, int] = {}
    max_tree_depth = 0

    # Track citation contexts per version so `frequency` reflects single-document occurrences
    # (from the latest parsed version where the key appears, rather than multiplying by num_versions).
    per_ver_contexts: Dict[str, Dict[str, Dict[str, Any]]] = {}
    unresolved_cite_keys: Set[str] = set()

    sorted_versions = sorted(version_roots.keys(), key=_ver_int)

    for ver_str in sorted_versions:
        root = version_roots[ver_str]
        if root is None:
            hierarchy[ver_str] = {}
            continue

        _compute_base_hash(root)
        occ_counter: Dict[Tuple[str, str], int] = {}
        edges: Dict[str, str] = {}
        ver_ctx: Dict[str, Dict[str, Any]] = {}
        per_ver_contexts[ver_str] = ver_ctx

        # Count total leaf nodes in this version for normalized document position in [0, 1]
        leaf_nodes: List[DraftNode] = []

        def _collect_leaves(curr: DraftNode) -> None:
            if curr.kind in {"sentence", "formula", "figure"}:
                leaf_nodes.append(curr)
            for ch in curr.children:
                _collect_leaves(ch)

        _collect_leaves(root)
        total_leaves = max(1, len(leaf_nodes))
        leaf_index = 0

        def _assign(
            curr: DraftNode,
            parent_eid: Optional[str],
            depth: int,
            active_section_title: str,
        ) -> None:
            nonlocal raw_element_count, max_tree_depth, leaf_index
            max_tree_depth = max(max_tree_depth, depth)
            raw_element_count += 1

            code = KIND_TO_CODE.get(curr.kind, "sent")
            sig = (code, curr.base_hash)
            occ = occ_counter.get(sig, 0)
            occ_counter[sig] = occ + 1

            eid = f"{dir_id}#{code}_{curr.base_hash}" if occ == 0 else f"{dir_id}#{code}_{curr.base_hash}_{occ}"
            curr.element_id = eid

            if eid not in elements:
                elements[eid] = curr.content
                element_kinds[eid] = curr.kind
                counts_by_kind[curr.kind] = counts_by_kind.get(curr.kind, 0) + 1

            if parent_eid is not None and eid != parent_eid:
                edges[eid] = parent_eid

            sec_title = active_section_title
            if curr.kind in {"chapter", "section", "subsection", "subsubsection"} and curr.content:
                sec_title = curr.content

            is_leaf = curr.kind in {"sentence", "formula", "figure"}
            norm_pos = (leaf_index / total_leaves) if is_leaf else 0.0
            if is_leaf:
                leaf_index += 1

            for ckey in curr.cited_keys:
                if known_bib_keys and ckey not in known_bib_keys:
                    unresolved_cite_keys.add(ckey)
                info = ver_ctx.setdefault(
                    ckey,
                    {
                        "frequency": 0,
                        "first_depth": depth,
                        "section_titles": [],
                        "min_normalized_position": round(norm_pos, 6) if is_leaf else 0.0,
                    },
                )
                info["frequency"] += 1
                if depth < info["first_depth"]:
                    info["first_depth"] = depth
                if sec_title and sec_title not in info["section_titles"]:
                    info["section_titles"].append(sec_title)
                if is_leaf and norm_pos < info["min_normalized_position"]:
                    info["min_normalized_position"] = round(norm_pos, 6)

            for ch in curr.children:
                _assign(ch, eid, depth + 1, sec_title)

        _assign(root, None, 0, "")
        hierarchy[ver_str] = edges

    # Ensure every version listed in version_states appears in hierarchy
    for ver_str in sorted(version_states.keys(), key=_ver_int):
        hierarchy.setdefault(ver_str, {})

    # Merge citation contexts preferring the latest parsed version (fallback to earlier versions
    # only if a key was removed in later revisions).
    citation_contexts: Dict[str, Dict[str, Any]] = {}
    for ver_str in reversed(sorted_versions):
        for ckey, info in per_ver_contexts.get(ver_str, {}).items():
            if ckey not in citation_contexts:
                citation_contexts[ckey] = info
    citation_contexts = dict(sorted(citation_contexts.items()))

    hierarchy_payload = {
        "elements": elements,
        "hierarchy": hierarchy,
        "version_states": version_states,
        "element_kinds": element_kinds,
    }
    stats = {
        "raw_element_count": raw_element_count,
        "dedup_element_count": len(elements),
        "tree_max_depth": max_tree_depth,
        "counts_by_kind": counts_by_kind,
        "unresolved_cite_keys": sorted(unresolved_cite_keys),
        "citation_contexts": citation_contexts,
    }
    return hierarchy_payload, stats
