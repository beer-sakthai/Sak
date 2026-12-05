#!/usr/bin/env python3
"""Reject pull-request diffs that hand-edit mirrored persona package copies.

Canonical package code lives in ``personas/sakthai/`` and is mirrored into the
five sibling persona directories via ``make sync-personas`` (ADR-0001).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_personas  # noqa: E402


def _normalize_path(raw: str) -> str:
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def find_hand_edited_mirrors(changed_files: Sequence[str]) -> list[str]:
    """Return sorted mirror paths modified without their canonical ``personas/sakthai`` counterpart."""
    normalized = [_normalize_path(p) for p in changed_files if p and _normalize_path(p)]
    changed_set = set(normalized)
    offenders: set[str] = set()

    for path in normalized:
        parts = PurePosixPath(path).parts
        if len(parts) < 3 or parts[0] != "personas" or parts[1] not in sync_personas.COPIES:
            continue
        rel_parts = parts[2:]
        if not sync_personas._is_parity_py(Path(*rel_parts)):
            continue
        canonical = f"personas/{sync_personas.CANONICAL}/{PurePosixPath(*rel_parts).as_posix()}"
        if canonical not in changed_set:
            offenders.add(path)

    return sorted(offenders)


def changed_files_for_range(
    base: str,
    head: str = "HEAD",
    *,
    cwd: Path | None = None,
) -> list[str]:
    """Return repository-relative changed paths between ``base`` and ``head``."""
    clean_base = base.strip()
    clean_head = head.strip()
    if not clean_base or clean_base.startswith("-"):
        raise ValueError(f"Invalid base ref: {base!r}")
    if not clean_head or clean_head.startswith("-"):
        raise ValueError(f"Invalid head ref: {head!r}")

    proc = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", f"{clean_base}...{clean_head}"],
        cwd=cwd or sync_personas.REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [entry for entry in proc.stdout.split("\0") if entry]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--base",
        help="Base git ref or commit SHA for pull-request diff.",
    )
    source.add_argument(
        "--changed-files",
        nargs="*",
        help="Explicit repository-relative changed file paths.",
    )
    parser.add_argument(
        "--head",
        default="HEAD",
        help="Head git ref (default: HEAD).",
    )
    parser.add_argument(
        "--skip-parity-check",
        action="store_true",
        help="Skip running sync_personas.py --check after diff inspection.",
    )
    args = parser.parse_args(argv)

    if args.changed_files is not None:
        changed = list(args.changed_files)
    else:
        try:
            changed = changed_files_for_range(args.base, args.head)
        except (ValueError, subprocess.CalledProcessError) as exc:
            detail = (
                (exc.stderr or "").strip()
                if isinstance(exc, subprocess.CalledProcessError)
                else str(exc)
            )
            print(
                f"Error: failed to determine changed files ({detail or exc}).",
                file=sys.stderr,
            )
            return 1

    offenders = find_hand_edited_mirrors(changed)
    if offenders:
        print(
            "Error: hand-edited mirrored persona file(s) detected without matching canonical changes:",
            file=sys.stderr,
        )
        for offender in offenders:
            rel = "/".join(PurePosixPath(offender).parts[2:])
            print(
                f"  - {offender}  (canonical: personas/{sync_personas.CANONICAL}/{rel})",
                file=sys.stderr,
            )
        print(
            "Edit personas/sakthai/<rel> instead, then run 'make sync-personas'.",
            file=sys.stderr,
        )
        return 1

    if not args.skip_parity_check:
        rc = sync_personas.main(["--check"])
        if rc != 0:
            return rc

    print("Persona mirror guard passed: no hand-edited mirrors detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
