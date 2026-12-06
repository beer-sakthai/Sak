#!/usr/bin/env python3
"""Stage and run mutmut against canonical sources under a standard src/ layout."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def _rewrite_source_path(raw: str, repo_root: Path, stage_dir: Path) -> str:
    stripped = raw.strip()
    if not stripped:
        raise ValueError("Empty mutation source path.")

    repo_resolved = repo_root.resolve()
    canonical_root = (repo_resolved / "personas" / "sakthai").resolve()
    staged_root = (stage_dir.resolve() / "src" / "sakthai").resolve()
    path = Path(stripped)

    if not path.is_absolute() and path.parts[:2] == ("src", "sakthai"):
        staged_resolved = (stage_dir.resolve() / path).resolve(strict=False)
        if not staged_resolved.is_relative_to(staged_root):
            raise ValueError(f"Mutation target {raw!r} escapes staged package {staged_root}")
        rel = staged_resolved.relative_to(staged_root)
    else:
        resolved = (path if path.is_absolute() else (repo_resolved / path)).resolve(strict=False)
        if not resolved.is_relative_to(canonical_root):
            raise ValueError(
                f"Mutation target {raw!r} resolves outside canonical package {canonical_root}"
            )
        rel = resolved.relative_to(canonical_root)
        staged_resolved = (staged_root / rel).resolve(strict=False)
        if not staged_resolved.is_relative_to(staged_root):
            raise ValueError(f"Staged target for {raw!r} escapes staged package {staged_root}")

    return "src/sakthai" if rel == Path(".") else (Path("src/sakthai") / rel).as_posix()


def _rewrite_watched_pattern(raw: str) -> str:
    return f"_watched_configs/{raw.lstrip('/')}"


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        if len(value) <= 1:
            inner = ", ".join(_format_toml_value(item) for item in value)
            return f"[{inner}]"
        items = "\n".join(f"    {_format_toml_value(item)}," for item in value)
        return f"[\n{items}\n]"
    raise TypeError(f"Unsupported TOML value type: {type(value).__name__}")


def _render_toml_section(name: str, data: dict[str, Any]) -> str:
    lines = [f"[{name}]"]
    for key, value in data.items():
        lines.append(f"{key} = {_format_toml_value(value)}")
    return "\n".join(lines) + "\n"


def stage_workspace(
    repo_root: Path,
    *,
    source_overrides: list[str] | None = None,
    clean: bool = False,
) -> Path:
    """Create or refresh ``mutants/_stage`` with ``src/sakthai`` mirroring ``personas/sakthai``."""
    stage_dir = repo_root / "mutants" / "_stage"
    if clean and stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    src_pkg = stage_dir / "src" / "sakthai"
    if src_pkg.exists():
        shutil.rmtree(src_pkg)
    src_pkg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        repo_root / "personas" / "sakthai",
        src_pkg,
        symlinks=True,
        ignore_dangling_symlinks=True,
        ignore=_COPY_IGNORE,
    )

    tests_dst = stage_dir / "tests"
    if tests_dst.exists():
        shutil.rmtree(tests_dst)
    shutil.copytree(
        repo_root / "tests",
        tests_dst,
        symlinks=True,
        ignore_dangling_symlinks=True,
        ignore=_COPY_IGNORE,
    )

    lock_src = repo_root / "uv.lock"
    if lock_src.is_file():
        shutil.copy2(lock_src, stage_dir / "uv.lock")

    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    pytest_cfg = dict(pyproject.get("tool", {}).get("pytest", {}).get("ini_options", {}))
    mutmut_cfg = dict(pyproject.get("tool", {}).get("mutmut", {}))

    watched_dir = stage_dir / "_watched_configs"
    if watched_dir.exists():
        shutil.rmtree(watched_dir)
    watched_dir.mkdir(parents=True, exist_ok=True)
    raw_watched = [str(p) for p in mutmut_cfg.get("cache_invalidation_files", [])]
    for pattern in raw_watched:
        for matched in sorted(repo_root.glob(pattern)):
            if matched.is_file():
                rel = matched.relative_to(repo_root)
                dest = watched_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(matched, dest)

    raw_sources = (
        list(source_overrides)
        if source_overrides
        else [str(p) for p in mutmut_cfg.get("source_paths", [])]
    )
    mutmut_cfg["source_paths"] = [
        _rewrite_source_path(p, repo_root, stage_dir) for p in raw_sources
    ]
    if "also_copy" in mutmut_cfg:
        mutmut_cfg["also_copy"] = [
            _rewrite_source_path(str(p), repo_root, stage_dir) for p in mutmut_cfg["also_copy"]
        ]
    if "cache_invalidation_files" in mutmut_cfg:
        mutmut_cfg["cache_invalidation_files"] = [
            _rewrite_watched_pattern(str(p)) for p in raw_watched
        ]

    rendered = "\n".join(
        [
            _render_toml_section("tool.pytest.ini_options", pytest_cfg),
            _render_toml_section("tool.mutmut", mutmut_cfg),
        ]
    )
    tomllib.loads(rendered)
    (stage_dir / "pyproject.toml").write_text(rendered, encoding="utf-8")
    return stage_dir


def evaluate_stats(stats_path: Path) -> int:
    """Return 0 when stats exist with zero surviving mutants, else 1."""
    if not stats_path.is_file():
        print(f"mutmut did not produce {stats_path}", file=sys.stderr)
        return 1
    data = json.loads(stats_path.read_text(encoding="utf-8"))
    survived = int(data.get("survived", 0))
    if survived > 0:
        print(f"mutmut found {survived} surviving mutant(s)", file=sys.stderr)
        return 1
    return 0


def _export_results(stage_dir: Path, mutants_out_dir: Path, *, print_stdout: bool) -> None:
    mutants_out_dir.mkdir(parents=True, exist_ok=True)
    if not stage_dir.is_dir():
        return

    res_proc = subprocess.run(
        [sys.executable, "-m", "mutmut", "results"],
        cwd=stage_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    (mutants_out_dir / "mutmut-results.txt").write_text(res_proc.stdout or "", encoding="utf-8")
    if print_stdout and res_proc.stdout:
        print(res_proc.stdout, end="")

    stage_stats = stage_dir / "mutants" / "mutmut-cicd-stats.json"
    out_stats = mutants_out_dir / "mutmut-cicd-stats.json"
    stage_stats.unlink(missing_ok=True)
    out_stats.unlink(missing_ok=True)

    subprocess.run(
        [sys.executable, "-m", "mutmut", "export-cicd-stats"],
        cwd=stage_dir,
        check=False,
    )
    if stage_stats.is_file():
        shutil.copy2(stage_stats, out_stats)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stage and run mutmut on SakThai core seams.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory.",
    )
    parser.add_argument(
        "--source",
        action="append",
        dest="source",
        default=None,
        help="Override [tool.mutmut].source_paths entry (repeatable).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing mutants/_stage directory before staging.",
    )
    parser.add_argument(
        "--max-children",
        type=int,
        default=None,
        help="Optional --max-children forwarded to mutmut run.",
    )
    parser.add_argument(
        "--results-only",
        action="store_true",
        help="Export mutmut results and stats from existing mutants/_stage without running.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    mutants_out_dir = repo_root / "mutants"
    stage_dir = mutants_out_dir / "_stage"

    if not args.results_only:
        try:
            stage_dir = stage_workspace(repo_root, source_overrides=args.source, clean=args.clean)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        cmd = [sys.executable, "-m", "mutmut", "run"]
        if args.max_children is not None:
            cmd.extend(["--max-children", str(args.max_children)])
        run_proc = subprocess.run(cmd, cwd=stage_dir, check=False)
        _export_results(stage_dir, mutants_out_dir, print_stdout=True)
        if run_proc.returncode != 0:
            return run_proc.returncode
        return evaluate_stats(mutants_out_dir / "mutmut-cicd-stats.json")

    _export_results(stage_dir, mutants_out_dir, print_stdout=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
