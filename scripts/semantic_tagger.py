"""Semantic version tag calculation and release helper for House of Sak.

The package version in pyproject.toml is the single source of truth. The git
tag for a release is always ``v<version>``. A new tag/release is created only
when ``v<version>`` does not already exist, so advancing the release stream
means bumping ``version`` in pyproject.toml.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path


def parse_semver(tag_str: str) -> tuple[int, int, int]:
    """Parse a semantic version string (with or without 'v' prefix) into (major, minor, patch)."""
    cleaned = tag_str.strip().lstrip("v")
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", cleaned)
    if not match:
        raise ValueError(f"Invalid semver tag: {tag_str!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def format_semver(major: int, minor: int, patch: int, prefix: str = "v") -> str:
    """Format (major, minor, patch) into a SemVer tag string."""
    return f"{prefix}{major}.{minor}.{patch}"


def read_pyproject_version(pyproject_path: Path | None = None) -> str:
    """Read ``[project] version`` from pyproject.toml. Returns the bare version string."""
    path = pyproject_path or (Path.cwd() / "pyproject.toml")
    with open(path, "rb") as f:
        data = tomllib.load(f)
    try:
        version = data["project"]["version"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"No [project] version in {path}") from exc
    if not isinstance(version, str):
        raise ValueError(f"[project] version in {path} is not a string: {version!r}")
    return version


def tag_exists(tag: str, repo_dir: Path | None = None) -> bool:
    """Return True if an exact git tag already exists in the repository."""
    try:
        proc = subprocess.run(
            ["git", "tag", "-l", tag],
            cwd=repo_dir or Path.cwd(),
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
    return any(line.strip() == tag for line in proc.stdout.splitlines())


def write_github_output(outputs: dict[str, str]) -> None:
    """Write outputs to GITHUB_OUTPUT file if running in GitHub Actions."""
    gh_output_path = os.environ.get("GITHUB_OUTPUT")
    if not gh_output_path:
        return
    with open(gh_output_path, "a", encoding="utf-8") as f:
        for key, val in outputs.items():
            f.write(f"{key}={val}\n")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for semantic tagger."""
    parser = argparse.ArgumentParser(description="Derive the release tag from pyproject.toml.")
    parser.add_argument(
        "--fallback",
        default="v2.0.0",
        help="Tag used only when pyproject.toml has no readable version (default: v2.0.0).",
    )
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=None,
        help="Target git repository directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print calculated tag without modifying outputs.",
    )
    args = parser.parse_args(argv)

    repo_dir = args.repo_dir or Path.cwd()

    try:
        version = read_pyproject_version(repo_dir / "pyproject.toml")
        candidate = format_semver(*parse_semver(version), prefix="v")
    except (FileNotFoundError, ValueError):
        candidate = args.fallback

    exists = tag_exists(candidate, repo_dir)
    has_bump = not exists
    next_tag = candidate if has_bump else ""

    print(f"Pyproject version tag: {candidate}")
    print(f"Tag already exists: {exists}")
    print(f"Next Tag: {next_tag or '(none - tag already exists)'}")

    outputs = {
        "next_tag": next_tag,
        "has_bump": "true" if has_bump else "false",
    }

    if not args.dry_run:
        write_github_output(outputs)

    return 0


if __name__ == "__main__":
    sys.exit(main())
