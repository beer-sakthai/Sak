#!/usr/bin/env python3
"""Hermetic relative-link and anchor checker for the repo's Markdown.

Validates, offline, that every *relative* Markdown link resolves:

* a link to another file (``[x](../dir/file.md)``, ``[x](img.png)``) must point
  at a path that exists on disk, relative to the linking file;
* a link with a fragment into a Markdown file (``[x](other.md#section)``) must
  point at a heading that exists in that file;

Same-file ``#anchor`` links are intentionally **not** checked here — markdownlint
rule MD051 already validates those, and duplicating it would risk disagreeing
with it. External links (``http:``, ``https:``, ``mailto:`` …) are never
fetched. Links inside fenced or inline code are ignored so example snippets do
not raise false positives.

The anchor algorithm mirrors markdownlint/GitHub so that cross-file fragment
checks agree with MD051's same-file checks.

Usage::

    python scripts/check_markdown_links.py [ROOT ...]

With no argument it scans the repository root. Exit status is 1 if any link is
unresolved, 0 otherwise. Stdlib only; no network.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Directories/files skipped, mirroring .markdownlint-cli2.jsonc "ignores".
IGNORED_DIR_PARTS = frozenset(
    {"node_modules", ".venv", "build", ".worktrees", ".superpowers", ".git"}
)
IGNORED_RELPATHS = frozenset({"docs/superpowers/plans", "docs/mcp-deprecations.md"})

EXTERNAL_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# Inline link: [text](target).  Target stops at whitespace or ')'.
LINK_RE = re.compile(r"(?<!\\)\[(?:[^\]]*)\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
# Explicit heading id:  ## Title {#custom-id}
ANCHOR_ATTR_RE = re.compile(r"\{(#[a-z\d]+(?:[-_]+[a-z\d]+)*)\}")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


def slugify(text: str) -> str:
    """Return the GitHub/markdownlint HTML fragment for heading ``text``."""
    kept = []
    for ch in text.lower():
        if ch in "- ":
            kept.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "M", "N") or cat == "Pc":
            kept.append(ch)
    return "#" + "".join(kept).replace(" ", "-")


def _strip_inline_markup(text: str) -> str:
    text = ANCHOR_ATTR_RE.sub("", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links -> their text
    return text.replace("`", "").replace("*", "").replace("_", "").strip()


def heading_anchors(markdown: str) -> set[str]:
    """Every valid same-file fragment for ``markdown`` (headings + {#ids})."""
    anchors: set[str] = {"#top"}
    counts: dict[str, int] = {}
    in_fence = False
    fence = ""
    for line in markdown.splitlines():
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(2)[0]
            if not in_fence:
                in_fence, fence = True, marker
            elif line.strip()[:1] == fence:
                in_fence = False
            continue
        if in_fence:
            continue
        hm = HEADING_RE.match(line)
        if not hm:
            continue
        raw = hm.group(2)
        for explicit in ANCHOR_ATTR_RE.findall(raw):
            anchors.add(explicit)
        base = slugify(_strip_inline_markup(raw))
        seen = counts.get(base, 0)
        counts[base] = seen + 1
        anchors.add(base if seen == 0 else f"{base}-{seen}")
    return anchors


def iter_links(markdown: str):
    """Yield (lineno, target) for inline links outside code, 1-indexed."""
    in_fence = False
    fence = ""
    for lineno, line in enumerate(markdown.splitlines(), 1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(2)[0]
            if not in_fence:
                in_fence, fence = True, marker
            elif line.strip()[:1] == fence:
                in_fence = False
            continue
        if in_fence:
            continue
        # drop inline code spans so example links are ignored
        bare = re.sub(r"`[^`]*`", "", line)
        for match in LINK_RE.finditer(bare):
            yield lineno, match.group(1)


def _anchor_cache():
    cache: dict[Path, set[str]] = {}

    def get(path: Path) -> set[str]:
        if path not in cache:
            try:
                cache[path] = heading_anchors(path.read_text(encoding="utf-8"))
            except OSError:
                cache[path] = set()
        return cache[path]

    return get


def check_markdown(root: Path) -> list[tuple[Path, int, str, str]]:
    """Return (file, line, target, reason) for every unresolved relative link."""
    root = root.resolve()
    problems: list[tuple[Path, int, str, str]] = []
    anchors_of = _anchor_cache()
    for md in sorted(root.rglob("*.md")):
        if _ignored(md, root):
            continue
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        for lineno, target in iter_links(text):
            reason = _resolve(target, md, anchors_of)
            if reason:
                problems.append((md, lineno, target, reason))
    return problems


def _ignored(path: Path, root: Path) -> bool:
    if IGNORED_DIR_PARTS.intersection(path.parts):
        return True
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return False
    return any(rel == ig or rel.startswith(ig + "/") for ig in IGNORED_RELPATHS)


def _resolve(target: str, source: Path, anchors_of) -> str | None:
    if target.startswith("#"):
        return None  # same-file anchor: owned by markdownlint MD051
    if target.startswith("//") or EXTERNAL_SCHEME.match(target):
        return None  # external or protocol-relative
    path_part, _, frag = target.partition("#")
    if not path_part:
        return None
    dest = (source.parent / path_part).resolve()
    if not dest.exists():
        return "target not found"
    if frag and dest.suffix.lower() == ".md" and ("#" + frag) not in anchors_of(dest):
        return f"no heading for #{frag}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "roots",
        nargs="*",
        type=Path,
        default=[REPO_ROOT],
        help="directories to scan (default: repository root)",
    )
    args = parser.parse_args(argv)
    problems: list[tuple[Path, int, str, str]] = []
    for root in args.roots:
        problems.extend(check_markdown(root))
    for md, lineno, target, reason in problems:
        try:
            shown = md.relative_to(Path.cwd())
        except ValueError:
            shown = md
        print(f"{shown}:{lineno}: {reason}: {target}")
    if problems:
        print(f"\n{len(problems)} unresolved link(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
