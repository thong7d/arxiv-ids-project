"""Unit tests for 3-tier BibTeX extraction, uncited master.bib pruning, field unionization, and key rewriting."""

from pathlib import Path

from ids_arxiv.parser.bib_extractor import (
    RawBibEntry,
    extract_citations_and_strip_bib_regions,
    extract_version_references,
    parse_bib_text_tolerant,
    parse_bibitem_blocks,
)
from ids_arxiv.parser.deduplicator import deduplicate_references, format_bibtex
from ids_arxiv.parser.normalizer import rewrite_citations_in_text


def test_tolerant_bib_parser_handles_strings_nested_braces_and_malformed_entry():
    bib = """
    @STRING{neurips = "Advances in Neural Information Processing Systems"}

    @inproceedings{vaswani2017,
      author = {Vaswani, Ashish and Shazeer, Noam},
      title = {{Attention} Is All You Need: A {Transformer} Architecture},
      booktitle = neurips,
      year = 2017,
      doi = {https://doi.org/10.5555/3295222.3295349}
    }

    @article{broken_entry_no_comma
      title = {Broken}
    }

    @article{umlaut2020,
      author = {Schr{\\"o}dinger, Erwin},
      title = {Quantum {Mechanics}},
      journal = {Phys. Rev.},
      year = {2020},
      eprint = {2001.01234v2}
    }
    """
    entries = parse_bib_text_tolerant(bib, version_str="1")
    keys = [e.citation_key for e in entries]
    assert keys == ["vaswani2017", "umlaut2020"]
    assert entries[0].authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert entries[0].journal == "Advances in Neural Information Processing Systems"
    assert entries[0].doi == "10.5555/3295222.3295349"
    assert "Schrödinger" in entries[1].authors[0]
    assert entries[1].arxiv_id == "2001.01234"


def test_uncited_entries_pruned_from_master_bib(tmp_path: Path):
    vdir = tmp_path / "v1"
    vdir.mkdir()
    (vdir / "refs.bib").write_text(
        "@article{cited_paper, author={Alice Smith}, title={Cited Work}, year={2024}}\n"
        "@article{unused_dump_1, author={Bob Jones}, title={Unused 1}, year={2020}}\n"
        "@article{unused_dump_2, author={Carol Roe}, title={Unused 2}, year={2021}}\n",
        encoding="utf-8",
    )
    body = "We build upon \\citep[see][]{cited_paper}.\n\\bibliography{refs}\n"
    scan = extract_citations_and_strip_bib_regions(body)
    assert scan.cited_keys == {"cited_paper"}
    assert "\\bibliography" not in scan.stripped_body

    extracted, stats = extract_version_references(vdir, "1", scan, scan.cited_keys, scan.has_nocite_star)
    assert [e.citation_key for e in extracted] == ["cited_paper"]
    assert stats["uncited_bib_pruned"] == 2


def test_bibitem_parsing_newblock_and_quoted():
    block = r"""
    \bibitem[Vaswani et al.(2017)]{attn17}
    A. Vaswani and N. Shazeer.
    \newblock Attention Is All You Need.
    \newblock In \emph{NeurIPS}, 2017. arXiv:1706.03762.

    \bibitem{smith22}
    J. Smith, ``Graph Neural Networks for Citations'', Journal of Data Science, 2022, doi:10.1000/jds.2022.1.
    """
    entries = parse_bibitem_blocks([block], version_str="1")
    assert len(entries) == 2
    assert entries[0].citation_key == "attn17"
    assert entries[0].title == "Attention Is All You Need"
    assert entries[0].year == 2017
    assert entries[0].arxiv_id == "1706.03762"
    assert entries[1].citation_key == "smith22"
    assert entries[1].title == "Graph Neural Networks for Citations"
    assert entries[1].doi == "10.1000/jds.2022.1"


def test_reference_dedup_field_union_part_conflict_and_per_version_keymap():
    raw = [
        # Same underlying paper across v1, v2, v3 with partial fields and different keys
        RawBibEntry(
            citation_key="vaswani_v1",
            version="1",
            source_tier="bibitem",
            entry_type="misc",
            title="Attention Is All You Need",
            authors=["A. Vaswani"],
            year=2017,
            arxiv_id="1706.03762",
        ),
        RawBibEntry(
            citation_key="attention_neurips",
            version="2",
            source_tier="bib",
            entry_type="inproceedings",
            title="Attention Is All You Need",
            authors=["Ashish Vaswani", "Noam Shazeer"],
            year=None,  # missing year in v2
            doi="10.5555/3295222.3295349",
            journal="NeurIPS",
            arxiv_id="1706.03762",
        ),
        # Part I vs Part II must NOT merge despite high title similarity & same author/year
        RawBibEntry(
            citation_key="knuth_p1",
            version="1",
            source_tier="bib",
            entry_type="article",
            title="Mathematical Foundations of Parsing — Part I",
            authors=["Donald Knuth"],
            year=2021,
        ),
        RawBibEntry(
            citation_key="knuth_p2",
            version="1",
            source_tier="bib",
            entry_type="article",
            title="Mathematical Foundations of Parsing — Part II",
            authors=["Donald Knuth"],
            year=2021,
        ),
        # Same key ' reused_key ' pointing to TWO DIFFERENT papers in v1 vs v2
        RawBibEntry(
            citation_key="reused_key",
            version="1",
            source_tier="bib",
            entry_type="article",
            title="First Completely Distinct Paper on Cosmology",
            authors=["Alice Brown"],
            year=2019,
            doi="10.1000/cosmo.1",
        ),
        RawBibEntry(
            citation_key="reused_key",
            version="2",
            source_tier="bib",
            entry_type="article",
            title="Second Unrelated Paper on Quantum Computing",
            authors=["Bob Green"],
            year=2023,
            doi="10.1000/quantum.2",
        ),
    ]

    canonical, ver_map, fb_map, stats = deduplicate_references(raw)
    assert stats["dedup_bib_count"] == 5

    # Check Field Unionization on Vaswani entry
    vas = next(c for c in canonical if c["citation_key"] == "vaswani_v1")
    assert vas["year"] == 2017  # preserved from v1
    assert vas["doi"] == "10.5555/3295222.3295349"  # unionized from v2
    assert vas["journal"] == "NeurIPS"  # unionized from v2
    assert vas["entry_type"] == "inproceedings"  # upgraded from misc
    assert vas["authors"] == ["Ashish Vaswani", "Noam Shazeer"]  # fuller bib list preferred

    # Check per-version key_map disambiguates reused_key
    assert ver_map[("1", "reused_key")] == "reused_key"
    assert ver_map[("2", "reused_key")] == "reused_key_v2"

    # Check multi-key citation rewrite & deduplication when two keys collapse to one
    sent_v2 = "Prior work \\citep[e.g.,][p.~4]{vaswani_v1, attention_neurips, reused_key} showed this."
    rewritten, r_cnt, used = rewrite_citations_in_text(sent_v2, "2", ver_map, fb_map)
    assert rewritten == "Prior work \\citep[e.g.,][p.~4]{vaswani_v1, reused_key_v2} showed this."
    assert r_cnt == 2
    assert used == ["vaswani_v1", "reused_key_v2"]

    bib_out = format_bibtex(canonical)
    assert "@inproceedings{vaswani_v1," in bib_out
    assert "@article{reused_key_v2," in bib_out
