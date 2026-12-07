"""Coverage-focused tests for ``sakthai.cli.wiki`` (statements + branches)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from sakthai.cli import main
from sakthai.cli import wiki as wiki_mod
from sakthai.cli.wiki import (
    generate_sidebar,
    ingest_knowledge_item,
    init_wiki_structure,
    query_knowledge_base,
    sanitize_wiki_filename,
    sync_docs_to_wiki,
    validate_wikilinks,
)


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_sanitize_wiki_filename() -> None:
    assert sanitize_wiki_filename("my-cool_page.md") == "My Cool Page.md"


# ---------------------------------------------------------------- validate_wikilinks


def test_validate_missing_docs_dir(tmp_path: Path) -> None:
    report = validate_wikilinks(tmp_path / "nope")
    assert report["valid"] is False
    assert report["total_pages"] == 0
    assert "does not exist" in report["broken_links"][0]["error"]


def test_validate_wikilink_variants(tmp_path: Path) -> None:
    docs = tmp_path / "repo" / "docs"
    _write(docs / "images" / "pic.png", "x")
    _write(docs / "raw.txt", "x")
    _write(docs / "sub" / "deep.md", "# deep")
    _write(docs / "other.md", "# other")
    _write(docs / "Orphan.md", "# orphan")
    _write(docs / "README.md", "# readme")
    _write(
        docs / "page.md",
        "\n".join(
            [
                "[[Home]]",  # special target
                "[[Show|other]]",  # display|target
                "[[other#anchor]]",  # anchor stripped
                "[[#same-page]]",  # anchor only -> skip
                "[[Disp|#same-page]]",  # display + anchor only -> skip
                "[[sub/deep]]",  # rel path
                "[[deep.md]]",  # stem lookup
                "[[raw.txt]]",  # exists on disk
                "[[pic.png]]",  # images dir
                "[[https://example.com/x]]",  # http
                "[[Missing Page]]",  # broken
                "| a \\| b | [[other]] |",  # escaped pipe in table
                "`[[inline-code]]` and",
                "```",
                "[[fenced-code]]",
                "```",
                "[[after-fence]]",  # line number must stay accurate
            ]
        ),
    )
    report = validate_wikilinks(docs)
    targets = {b["target"]: b["line"] for b in report["broken_links"]}
    assert set(targets) == {"Missing Page", "after-fence"}
    assert targets["Missing Page"] == 11
    assert targets["after-fence"] == 17
    assert report["valid"] is False
    assert "Orphan.md" in report["orphaned_pages"]
    assert "README.md" not in report["orphaned_pages"]
    assert "other.md" not in report["orphaned_pages"]
    assert report["total_pages"] == 5
    assert "sub/deep.md" in report["pages"]


def test_validate_markdown_links(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    docs = repo / "docs"
    _write(repo / "root-note.md", "# root")
    _write(repo / "extra.md", "# extra")
    _write(docs / "target.md", "# t")
    _write(docs / "sub" / "sibling.md", "# s")
    abs_file = _write(tmp_path / "abs" / "exists.md", "# abs")
    _write(
        docs / "sub" / "src.md",
        "\n".join(
            [
                "[web](https://example.com)",
                "[mail](mailto:a@b.c)",
                "[anchor](#frag)",
                "[blank]( )",
                "[sib](sibling.md#part)",
                "[docsrel](../target.md)",
                "[noext](sibling)",
                "[docsmd](target)",
                "[repo](/root-note.md)",
                "[repomd](/extra)",
                f"[abs](file://{abs_file})",
                "[repo-file](file:///nowhere/Sak/root-note.md)",
                "[fam-file](file:///nowhere/Sak-Family-Agent/root-note.md)",
                "[nomatch-file](file:///nowhere/other/ghost.md)",
                "[sak-missing](file:///nowhere/Sak/ghost.md)",
                "[ghost](ghost.md)",
            ]
        ),
    )
    report = validate_wikilinks(docs)
    broken = {b["target"] for b in report["broken_links"]}
    assert broken == {
        "file:///nowhere/other/ghost.md",
        "file:///nowhere/Sak/ghost.md",
        "ghost.md",
    }
    assert report["total_links"] == 0
    assert "target.md" not in report["orphaned_pages"]


def test_validate_non_md_listing_skips_rel_alias(tmp_path: Path) -> None:
    """Defensive branch: a listed file without ``.md`` gets no extension-less alias."""

    class _OddGlobPath(type(Path())):  # type: ignore[misc]
        def glob(self, pattern: str) -> Any:
            return iter([self / "note.txt"])

    docs = _OddGlobPath(tmp_path / "docs")
    _write(docs / "note.txt", "[[note]]")
    report = validate_wikilinks(docs)
    assert report["pages"] == ["note.txt"]
    assert report["total_links"] == 1
    assert report["valid"] is True


# ---------------------------------------------------------------- sidebar / sync


def test_generate_sidebar_skips_specials(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    files = [
        _write(docs / "README.md", ""),
        _write(docs / "Home.md", ""),
        _write(docs / "_Sidebar.md", ""),
        _write(docs / "_Footer.md", ""),
        _write(docs / "zeta-page.md", ""),
        _write(docs / "alpha_page.md", ""),
    ]
    text = generate_sidebar(files, docs)
    lines = text.splitlines()
    assert "- [[Home]]" in lines
    assert lines.index("- [[Alpha Page|alpha_page]]") < lines.index("- [[Zeta Page|zeta-page]]")
    assert "README" not in text
    assert "_Sidebar" not in text


def test_sync_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        sync_docs_to_wiki(tmp_path / "none", tmp_path / "wiki")


def test_sync_full_with_assets_and_footer(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "images" / "a" / "pic.png", "png")
    (docs / "images" / "emptydir").mkdir(parents=True)
    _write(docs / "HOME.md", "# my home")
    _write(docs / "guide.md", "See [Other](./sub/other.md) and [X](../x/y-z.md).")
    _write(docs / "sub" / "other.md", "# other")
    _write(docs / "_Footer.md", "footer")
    _write(docs / "_Sidebar.md", "custom sidebar")
    wiki = tmp_path / "wiki"
    synced = sync_docs_to_wiki(docs, wiki)
    assert "images/a/pic.png" in synced
    assert (wiki / "images" / "a" / "pic.png").read_text() == "png"
    assert (wiki / "Home.md").read_text() == "# my home"
    assert (wiki / "guide.md").read_text() == "See [[Other|other]] and [[X|y-z]]."
    assert (wiki / "_Sidebar.md").read_text() == "custom sidebar"
    assert (wiki / "_Footer.md").read_text() == "footer"
    assert synced == sorted(set(synced))


def test_sync_home_from_readme(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "README.md", "# readme home")
    wiki = tmp_path / "wiki"
    synced = sync_docs_to_wiki(docs, wiki)
    assert (wiki / "Home.md").read_text() == "# readme home"
    assert "Home.md" in synced
    assert "- [[Home]]" in (wiki / "_Sidebar.md").read_text()
    assert not (wiki / "_Footer.md").exists()


def test_sync_default_home(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "page.md", "x")
    wiki = tmp_path / "wiki"
    sync_docs_to_wiki(docs, wiki)
    assert "Welcome to the official **House of Sak**" in (wiki / "Home.md").read_text()
    assert "[[Page|page]]" in (wiki / "_Sidebar.md").read_text()


def test_sync_home_copied_from_docs_when_not_globbed(tmp_path: Path) -> None:
    """Defensive branch: Home.md exists in docs but was not listed by the glob."""

    class _NoGlobPath(type(Path())):  # type: ignore[misc]
        def glob(self, pattern: str) -> Any:
            if pattern == "**/*.md":
                return iter(())
            return super().glob(pattern)

    docs = _NoGlobPath(tmp_path / "docs")
    _write(docs / "Home.md", "# listed late")
    wiki = tmp_path / "wiki"
    synced = sync_docs_to_wiki(docs, wiki)
    assert (wiki / "Home.md").read_text() == "# listed late"
    assert "Home.md" in synced


# ---------------------------------------------------------------- init / ingest / query


def test_init_wiki_structure_idempotent(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    first = init_wiki_structure(docs)
    names = {p.relative_to(docs).as_posix() for p in first}
    assert {
        "Home.md",
        "_Sidebar.md",
        "knowledge-base/SCHEMA.md",
        "knowledge-base/index.md",
        "knowledge-base/log.md",
        "knowledge-base/raw/.gitkeep",
    } <= names
    assert init_wiki_structure(docs) == []


def test_ingest_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        ingest_knowledge_item(tmp_path / "docs", tmp_path / "no.txt", "t", "c", [])


def test_ingest_without_log_or_index(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    src = _write(tmp_path / "src.txt", "body")
    dest = ingest_knowledge_item(docs, src, "!!!", "papers", ["a"])
    assert dest == docs / "knowledge-base" / "raw" / "papers" / "item.md"
    text = dest.read_text()
    assert text.startswith('---\ntitle: !!!\ncategory: papers\ntags: ["a"]')
    assert text.endswith("body")
    assert not (docs / "knowledge-base" / "log.md").exists()


def test_ingest_updates_log_and_index(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    init_wiki_structure(docs)
    src = _write(tmp_path / "src.txt", "body")
    dest = ingest_knowledge_item(docs, src, "My Title", "articles", ["x", "y"])
    assert dest.name == "my-title.md"
    kb = docs / "knowledge-base"
    assert "[[My Title|my-title]]" in (kb / "log.md").read_text()
    assert "with tags: x, y" in (kb / "log.md").read_text()
    assert "- [[My Title|my-title]] (articles)" in (kb / "index.md").read_text()


def test_ingest_index_without_raw_section(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "knowledge-base" / "index.md", "# custom index\n")
    src = _write(tmp_path / "src.txt", "body")
    ingest_knowledge_item(docs, src, "t", "c", [])
    assert (docs / "knowledge-base" / "index.md").read_text() == "# custom index\n"


def test_query_knowledge_base(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "hit-page.md", "Alpha\nalpha two\nALPHA three\nalpha four\n")
    _write(docs / "miss.md", "nothing here")
    results = query_knowledge_base(docs, "alpha")
    assert len(results) == 1
    assert results[0]["file"] == "hit-page.md"
    assert results[0]["title"] == "Hit Page"
    assert results[0]["snippets"] == ["Alpha", "alpha two", "ALPHA three"]
    assert query_knowledge_base(docs, "zzz") == []


# ---------------------------------------------------------------- CLI


def test_cli_status_text_and_json(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    init_wiki_structure(docs)
    _write(docs / "knowledge-base" / "entities" / "e.md", "e")
    runner = CliRunner()
    text = runner.invoke(main, ["wiki", "status", "--docs-dir", str(docs), "--no-color"])
    assert text.exit_code == 0
    assert "Entities    : 1" in text.output
    js = runner.invoke(main, ["wiki", "status", "--docs-dir", str(docs), "--json"])
    payload = json.loads(js.output)
    assert payload["ok"] is True
    assert payload["data"]["knowledge_base"]["entities"] == 1
    quiet = runner.invoke(main, ["wiki", "status", "--docs-dir", str(docs), "--quiet"])
    assert quiet.exit_code == 0
    assert quiet.output == ""


def test_cli_status_without_kb(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "a.md", "a")
    result = CliRunner().invoke(main, ["wiki", "status", "--docs-dir", str(docs), "--json"])
    kb = json.loads(result.output)["data"]["knowledge_base"]
    assert kb == {"entities": 0, "concepts": 0, "raw": 0, "queries": 0}


def test_cli_lint_fail_and_pass(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    _write(docs / "a.md", "[[Nope]]")
    runner = CliRunner()
    bad = runner.invoke(main, ["wiki", "lint", "--docs-dir", str(docs)])
    assert bad.exit_code == 1
    assert "Wiki lint failed" in bad.output
    assert "target 'Nope'" in bad.output

    _write(docs / "a.md", "[[b]]")
    _write(docs / "b.md", "[[a]]")
    ok = runner.invoke(main, ["wiki", "lint", "--docs-dir", str(docs)])
    assert ok.exit_code == 0
    assert "lint passed" in ok.output
    assert "orphaned" not in ok.output

    _write(docs / "c.md", "lonely")
    orphan = runner.invoke(main, ["wiki", "lint", "--docs-dir", str(docs)])
    assert orphan.exit_code == 0
    assert "1 unlinked orphaned pages" in orphan.output


def test_cli_sync(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    wiki = tmp_path / "wiki"
    _write(docs / "a.md", "[[Nope]]")
    runner = CliRunner()
    aborted = runner.invoke(
        main, ["wiki", "sync", "--docs-dir", str(docs), "--wiki-dir", str(wiki)]
    )
    assert aborted.exit_code == 1
    assert "sync aborted" in aborted.output
    assert not wiki.exists()

    forced = runner.invoke(
        main, ["wiki", "sync", "--docs-dir", str(docs), "--wiki-dir", str(wiki), "--no-lint"]
    )
    assert forced.exit_code == 0
    assert "Successfully synced" in forced.output
    assert (wiki / "a.md").exists()

    _write(docs / "a.md", "clean")
    clean = runner.invoke(main, ["wiki", "sync", "--docs-dir", str(docs), "--wiki-dir", str(wiki)])
    assert clean.exit_code == 0


def test_cli_init_ingest_query(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    runner = CliRunner()
    init = runner.invoke(main, ["wiki", "init", "--docs-dir", str(docs)])
    assert init.exit_code == 0
    assert "Scaffolding complete" in init.output
    assert "+ Home.md" in init.output

    src = _write(tmp_path / "note.txt", "needle in haystack")
    ing = runner.invoke(
        main,
        [
            "wiki",
            "ingest",
            str(src),
            "--docs-dir",
            str(docs),
            "--title",
            "Needle Note",
            "--tag",
            "a",
            "--tag",
            "b",
        ],
    )
    assert ing.exit_code == 0
    assert "Ingested: knowledge-base/raw/articles/needle-note.md" in ing.output

    found = runner.invoke(main, ["wiki", "query", "haystack", "--docs-dir", str(docs)])
    assert found.exit_code == 0
    assert "Found 1 matches for 'haystack'" in found.output
    assert "needle in haystack" in found.output
    assert "Needle Note (knowledge-base/raw/articles/needle-note.md)" in found.output

    none = runner.invoke(main, ["wiki", "query", "zzzz", "--docs-dir", str(docs)])
    assert none.exit_code == 0
    assert "No results found for 'zzzz'" in none.output


def test_module_exports() -> None:
    assert wiki_mod.wiki_cmd.name == "wiki"
