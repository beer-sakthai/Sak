"""Unit tests for scripts/check_markdown_links.py (the hermetic link checker)."""

from __future__ import annotations

from pathlib import Path

from scripts.check_markdown_links import (
    check_markdown,
    heading_anchors,
    iter_links,
    slugify,
)

# --- slugify: must match markdownlint/GitHub fragment generation --------------


def test_slugify_basic() -> None:
    assert slugify("Hello World") == "#hello-world"


def test_slugify_drops_punctuation_keeps_underscore() -> None:
    assert slugify("creds.service_account_email (SA)") == "#credsservice_account_email-sa"


def test_slugify_each_space_becomes_a_hyphen() -> None:
    # "A / B" -> the removed "/" leaves two spaces -> two hyphens.
    assert slugify("Self-signed / Private") == "#self-signed--private"
    assert slugify("Theming & UI") == "#theming--ui"


# --- heading_anchors ----------------------------------------------------------


def test_heading_anchors_collects_headings_and_top() -> None:
    anchors = heading_anchors("# Title\n\n## Sub Section\n")
    assert "#top" in anchors
    assert "#title" in anchors
    assert "#sub-section" in anchors


def test_heading_anchors_explicit_id() -> None:
    anchors = heading_anchors("## Granting roles — gcloud {#granting-roles-gcloud}\n")
    assert "#granting-roles-gcloud" in anchors


def test_heading_anchors_duplicate_suffix() -> None:
    anchors = heading_anchors("## Concept\n\ntext\n\n## Concept\n")
    assert "#concept" in anchors
    assert "#concept-1" in anchors


def test_heading_anchors_ignores_headings_in_code_fences() -> None:
    anchors = heading_anchors("```\n# Not A Heading\n```\n\n# Real\n")
    assert "#real" in anchors
    assert "#not-a-heading" not in anchors


# --- iter_links ---------------------------------------------------------------


def test_iter_links_finds_inline_links() -> None:
    links = list(iter_links("See [docs](./a.md) and [x](../b.md#frag)."))
    targets = [t for _, t in links]
    assert "./a.md" in targets
    assert "../b.md#frag" in targets


def test_iter_links_ignores_inline_code_and_fences() -> None:
    text = "Use `[fake](nope.md)` inline.\n\n```\n[also](nope2.md)\n```\n"
    assert list(iter_links(text)) == []


# --- check_markdown (end to end on a tmp tree) --------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_check_markdown_resolves_good_links(tmp_path: Path) -> None:
    _write(tmp_path / "a.md", "[to b](./b.md) and [sec](./b.md#the-heading)\n")
    _write(tmp_path / "b.md", "# The Heading\n")
    assert check_markdown(tmp_path) == []


def test_check_markdown_flags_missing_target(tmp_path: Path) -> None:
    _write(tmp_path / "a.md", "[gone](./missing.md)\n")
    problems = check_markdown(tmp_path)
    assert len(problems) == 1
    assert problems[0][3] == "target not found"
    assert problems[0][2] == "./missing.md"


def test_check_markdown_flags_bad_fragment(tmp_path: Path) -> None:
    _write(tmp_path / "a.md", "[sec](./b.md#no-such)\n")
    _write(tmp_path / "b.md", "# Real Heading\n")
    problems = check_markdown(tmp_path)
    assert len(problems) == 1
    assert problems[0][3] == "no heading for #no-such"


def test_check_markdown_skips_same_file_anchor_and_external(tmp_path: Path) -> None:
    # Same-file #anchor is owned by markdownlint MD051; external is never fetched.
    _write(
        tmp_path / "a.md",
        "[self](#whatever) and [ext](https://example.com/x) and [m](mailto:a@b.c)\n",
    )
    assert check_markdown(tmp_path) == []


def test_check_markdown_skips_ignored_dirs(tmp_path: Path) -> None:
    _write(tmp_path / "node_modules" / "pkg" / "readme.md", "[x](./missing.md)\n")
    assert check_markdown(tmp_path) == []
