#!/usr/bin/env python3
"""Read-only inventory of SKILL.md files across agent skill roots.

Reports skill names installed under more than one agent (duplicates) and names
whose content differs between copies (drift). The JSON manifest written by
``--out`` is consumed by later export and eval tasks.

Usage:
    python scripts/skills_inventory.py --root claude:sak:~/.claude/skills \\
        --root codex:vendor:~/.codex/skills --out manifest.json
"""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(?P<header>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)
_SKIPPED_DIRS = {".git", ".venv", "node_modules", "__pycache__", "marketplaces"}


@dataclass(frozen=True)
class Root:
    path: Path
    agent: str
    owner: str


@dataclass(frozen=True)
class SkillRecord:
    path: str
    name: str
    sha256: str
    owner: str
    agent: str


def _is_skipped(relative_parts: tuple[str, ...]) -> bool:
    dirs = relative_parts[:-1]
    if any(part in _SKIPPED_DIRS for part in dirs):
        return True
    return any(a == ".cache" and b == "uv" for a, b in zip(dirs, dirs[1:], strict=False))


def _skill_name(data: bytes, fallback: str) -> str:
    match = _FRONTMATTER_RE.match(data.decode("utf-8", errors="replace"))
    if not match:
        return fallback
    try:
        header: Any = yaml.safe_load(match.group("header"))
    except yaml.YAMLError:
        return fallback
    name = header.get("name") if isinstance(header, dict) else None
    return str(name).strip() if name and str(name).strip() else fallback


def scan(roots: Iterable[Root]) -> list[SkillRecord]:
    """Find every installed SKILL.md under the roots, sorted by path."""
    records: list[SkillRecord] = []
    for root in roots:
        if not root.path.is_dir():
            continue
        for skill_file in root.path.rglob("SKILL.md"):
            if not skill_file.is_file():
                continue
            if _is_skipped(skill_file.relative_to(root.path).parts):
                continue
            data = skill_file.read_bytes()
            records.append(
                SkillRecord(
                    path=str(skill_file),
                    name=_skill_name(data, skill_file.parent.name),
                    sha256=hashlib.sha256(data).hexdigest(),
                    owner=root.owner,
                    agent=root.agent,
                )
            )
    return sorted(records, key=lambda record: record.path)


def build_report(records: list[SkillRecord]) -> dict[str, Any]:
    """Summarize totals, cross-agent duplicates and same-name content drift."""
    agents: dict[str, set[str]] = defaultdict(set)
    hashes: dict[str, set[str]] = defaultdict(set)
    for record in records:
        agents[record.name].add(record.agent)
        hashes[record.name].add(record.sha256)
    return {
        "totals": {
            "files": len(records),
            "unique_names": len(agents),
            "unique_content": len({record.sha256 for record in records}),
        },
        "duplicates": {n: sorted(a) for n, a in sorted(agents.items()) if len(a) > 1},
        "drift": {n: sorted(h) for n, h in sorted(hashes.items()) if len(h) > 1},
        "skills": [asdict(record) for record in records],
    }


def _parse_root(value: str) -> Root:
    parts = value.split(":", 2)
    if len(parts) != 3 or not all(parts):
        raise argparse.ArgumentTypeError(f"expected AGENT:OWNER:PATH, got {value!r}")
    agent, owner, path = parts
    return Root(path=Path(path).expanduser(), agent=agent, owner=owner)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inventory SKILL.md files across agent roots.")
    parser.add_argument(
        "--root",
        action="append",
        required=True,
        type=_parse_root,
        metavar="AGENT:OWNER:PATH",
        help="skill root to scan (repeatable)",
    )
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    args = parser.parse_args(argv)

    report = build_report(scan(args.root))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    else:
        print(json.dumps(report["totals"], sort_keys=True))
        print(f"duplicates: {len(report['duplicates'])}")
        print(f"drift: {len(report['drift'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
