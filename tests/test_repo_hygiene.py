"""Verify repository hygiene.

- No committed scratch directories (.manus, profiles, apps/*/.agents).
- No tracked paths that differ only by case or Unicode form, which Windows or
  macOS cannot check out side by side.
"""

from __future__ import annotations

import itertools
import json
import subprocess
import unicodedata
import unittest
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PATHS = (
    REPO_ROOT / ".manus",
    REPO_ROOT / "profiles",
    REPO_ROOT / "apps" / "agent_workflow_framework",
    REPO_ROOT / "apps" / "sak_agent_dashboard" / ".agents",
    REPO_ROOT / "apps" / "sak_agent_dashboard" / "workflow_engine" / ".agents",
)


class TestRepoHygiene(unittest.TestCase):
    def test_no_forbidden_scratch_directories_exist(self) -> None:
        for path in FORBIDDEN_PATHS:
            with self.subTest(path=str(path.relative_to(REPO_ROOT))):
                self.assertFalse(
                    path.exists(),
                    f"Ephemeral scratch path {path.relative_to(REPO_ROOT)} must not exist in the repository",
                )

    def test_root_agents_dir_contains_only_project_rules(self) -> None:
        agents_dir = REPO_ROOT / ".agents"
        self.assertTrue(agents_dir.is_dir())
        items = {p.name for p in agents_dir.iterdir()}
        self.assertIn("AGENTS.md", items)
        self.assertTrue(items.issubset({"AGENTS.md", "environment.json", "skills"}))

    def test_environment_json_matches_ci_install_invariants(self) -> None:
        env_path = REPO_ROOT / ".agents" / "environment.json"
        self.assertTrue(env_path.is_file())
        data = json.loads(env_path.read_text(encoding="utf-8"))
        install = data.get("install")
        self.assertIsInstance(install, str)
        self.assertIn("uv sync --locked --all-extras --dev", install)
        self.assertIn("npm ci --no-audit --no-fund", install)
        self.assertNotIn("--no-workspaces", install)
        self.assertNotIn(".env.example", install)
        self.assertFalse((REPO_ROOT / "package.json").exists())
        self.assertFalse((REPO_ROOT / "package-lock.json").exists())

    def test_gitignore_blocks_subproject_agents_and_workflow_runs(self) -> None:
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("apps/*/.agents/", gitignore)
        self.assertIn(".workflow_runs/", gitignore)

    def test_readme_documents_the_real_canonical_package_path(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("personas/sakthai/", readme)
        self.assertNotIn("personas/sakthai/sakthai/", readme)

    def test_copilot_instructions_alignment(self) -> None:
        copilot_path = REPO_ROOT / ".github" / "copilot-instructions.md"
        self.assertTrue(copilot_path.is_file())
        text = copilot_path.read_text(encoding="utf-8")
        self.assertNotIn("sakthai-agent-v2", text)
        self.assertNotIn("fail_under = 85", text)
        self.assertIn("personas/sakthai", text)
        self.assertIn("--cov-fail-under=99.8", text)


def test_no_root_scratch_artifacts() -> None:
    """No PR bodies or scratch text files at the repository root.

    ``pr_description.txt`` (2,353 bytes) was a leftover PR body committed at the
    root. Anything matching these patterns is scratch, not source.
    """
    forbidden = ("pr_description.txt", "*.tmp", "*.bak", "scratch*.md")
    for pattern in forbidden:
        matches = REPO_ROOT.glob(pattern)
        assert not list(matches), f"scratch artifact at repository root: {pattern}"


def _collision_key(path: str) -> str:
    """Fold case and Unicode form, as case-insensitive filesystems such as APFS do."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def _case_collisions(tracked: Iterable[str]) -> list[tuple[str, str]]:
    """Return every pair of files or directories whose paths differ only by case or form."""
    spellings: dict[str, set[str]] = {}
    for name in tracked:
        path = PurePosixPath(name)
        for entry in (path, *path.parents):
            spellings.setdefault(_collision_key(str(entry)), set()).add(str(entry))
    return sorted(
        pair for group in spellings.values() for pair in itertools.combinations(sorted(group), 2)
    )


@pytest.mark.parametrize(
    ("tracked", "expected"),
    [
        (["docs/a.md", "docs/b.md", "src/a.md"], []),
        (["docs/Foo.md", "docs/foo.md"], [("docs/Foo.md", "docs/foo.md")]),
        (["Foo/a.md", "foo/a.md"], [("Foo", "foo"), ("Foo/a.md", "foo/a.md")]),
        # Directories collide even when no filename does.
        ([".Jules/learnings.md", ".jules/sentinel.md"], [(".Jules", ".jules")]),
        (["x/Sub/a.md", "x/sub/b.md"], [("x/Sub", "x/sub")]),
        # A file can collide with a directory.
        (["Build", "build/out.txt"], [("Build", "build")]),
        # Composed and decomposed accents are one name on macOS.
        (["caf\u00e9.md", "cafe\u0301.md"], [("cafe\u0301.md", "caf\u00e9.md")]),
        (["CAF\u00c9/a.md", "cafe\u0301/b.md"], [("CAF\u00c9", "cafe\u0301")]),
    ],
)
def test_case_collisions_are_detected(tracked: list[str], expected: list[tuple[str, str]]) -> None:
    assert _case_collisions(tracked) == expected


def test_no_tracked_paths_differ_only_by_case() -> None:
    """Windows and macOS merge such paths, so one silently overwrites the other."""
    listing = subprocess.run(
        ["git", "ls-files", "-z"],
        capture_output=True,
        check=True,
        cwd=REPO_ROOT,
    ).stdout.decode("utf-8", errors="surrogateescape")
    tracked = [name for name in listing.split("\0") if name]
    assert tracked, "git ls-files returned no tracked files"

    collisions = _case_collisions(tracked)
    assert not collisions, (
        "tracked paths differ only by case or Unicode form; rename one of each:\n"
        + ("\n".join(f"  {first!a} <-> {second!a}" for first, second in collisions))
    )


if __name__ == "__main__":
    unittest.main()
