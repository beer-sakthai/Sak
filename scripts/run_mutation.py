#!/usr/bin/env python3
"""Stage and run mutmut against canonical sources under a standard src/ layout."""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

_RESULT_LINE = re.compile(r"^\s*(?P<module>[\w.]+)\.x\S*__mutmut_\d+: (?P<status>.+?)\s*$")
# "suspicious" is an exit code mutmut does not recognize, so it is not proof of a kill.
_UNDETECTED = ("survived", "no tests", "suspicious")

_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def _rewrite_source_path(raw: str, repo_root: Path) -> str:
    stripped = raw.strip()
    if not stripped:
        raise ValueError("Empty mutation source path.")

    repo_resolved = repo_root.resolve()
    canonical_root = (repo_resolved / "personas" / "sakthai").resolve()
    path = Path(stripped)

    if not path.is_absolute() and path.parts[:2] == ("src", "sakthai"):
        norm = Path(os.path.normpath(path.as_posix()))
        if norm.parts[:2] != ("src", "sakthai"):
            raise ValueError(f"Mutation target {raw!r} escapes staged package src/sakthai")
        canonical_candidate = canonical_root.joinpath(*path.parts[2:])
        resolved = canonical_candidate.resolve(strict=False)
        if not resolved.is_relative_to(canonical_root):
            raise ValueError(
                f"Mutation target {raw!r} resolves outside canonical package {canonical_root}"
            )
        rel = resolved.relative_to(canonical_root)
    else:
        resolved = (path if path.is_absolute() else (repo_resolved / path)).resolve(strict=False)
        if not resolved.is_relative_to(canonical_root):
            raise ValueError(
                f"Mutation target {raw!r} resolves outside canonical package {canonical_root}"
            )
        rel = resolved.relative_to(canonical_root)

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
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    pytest_cfg = dict(pyproject.get("tool", {}).get("pytest", {}).get("ini_options", {}))
    mutmut_cfg = dict(pyproject.get("tool", {}).get("mutmut", {}))

    raw_watched = [str(p) for p in mutmut_cfg.get("cache_invalidation_files", [])]
    raw_sources = (
        list(source_overrides)
        if source_overrides
        else [str(p) for p in mutmut_cfg.get("source_paths", [])]
    )
    mutmut_cfg["source_paths"] = [_rewrite_source_path(p, repo_root) for p in raw_sources]
    if "also_copy" in mutmut_cfg:
        mutmut_cfg["also_copy"] = [
            _rewrite_source_path(str(p), repo_root) for p in mutmut_cfg["also_copy"]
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

    watched_dir = stage_dir / "_watched_configs"
    if watched_dir.exists():
        shutil.rmtree(watched_dir)
    watched_dir.mkdir(parents=True, exist_ok=True)
    for pattern in raw_watched:
        for matched in sorted(repo_root.glob(pattern)):
            if matched.is_file():
                rel = matched.relative_to(repo_root)
                dest = watched_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(matched, dest)

    (stage_dir / "pyproject.toml").write_text(rendered, encoding="utf-8")
    return stage_dir


def _undetected_by_module(results: str) -> tuple[dict[str, int], int]:
    """Count mutants no test detected per module, and mutants that were never checked."""
    undetected: collections.Counter[str] = collections.Counter()
    unchecked = 0
    for line in results.splitlines():
        match = _RESULT_LINE.match(line)
        if match is None:
            continue
        if match["status"] in _UNDETECTED:
            undetected[match["module"]] += 1
        elif match["status"] == "not checked":
            unchecked += 1
    return dict(sorted(undetected.items())), unchecked


def evaluate_results(
    stats_path: Path, results_path: Path, baseline_path: Path, *, update_baseline: bool = False
) -> int:
    """Return 0 when no module has more undetected mutants than its baseline, else 1.

    A module missing from the baseline is allowed none.
    """
    if not stats_path.is_file() or not results_path.is_file():
        print(f"mutmut did not produce {stats_path} and {results_path}", file=sys.stderr)
        return 1
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    undetected, unchecked = _undetected_by_module(results_path.read_text(encoding="utf-8"))
    if not stats.get("total") or unchecked:
        print(f"mutation run is incomplete: {unchecked} mutant(s) not checked", file=sys.stderr)
        return 1
    # If mutmut changes its output format, parsing nothing must not read as "no survivors".
    expected = sum(int(stats.get(key, 0)) for key in ("survived", "no_tests", "suspicious"))
    if sum(undetected.values()) != expected:
        print(
            f"parsed {sum(undetected.values())} undetected mutant(s) but mutmut reports {expected}",
            file=sys.stderr,
        )
        return 1

    if update_baseline:
        baseline_path.write_text(json.dumps(undetected, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {baseline_path}")
        return 0

    baseline: dict[str, int] = {}
    if baseline_path.is_file():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    regressed = False
    for module, count in undetected.items():
        allowed = baseline.get(module, 0)
        if count > allowed:
            regressed = True
            print(f"{module}: {count} undetected mutant(s), baseline {allowed}", file=sys.stderr)
        elif count < allowed:
            print(f"{module}: {count} undetected mutant(s), baseline {allowed}; lower the baseline")
    return 1 if regressed else 0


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
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Write this run's undetected counts to scripts/mutation_baseline.json (full runs only).",
    )
    args = parser.parse_args(argv)
    if args.update_baseline and args.source:
        parser.error("--update-baseline needs a full run, so it cannot be combined with --source")
    if args.update_baseline and args.results_only:
        parser.error("--update-baseline cannot be combined with --results-only")
    return args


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
        # Under CI, Hypothesis uses fixed examples. Random ones make the counts drift between
        # runs, and a baseline recorded locally would not match the weekly job.
        run_proc = subprocess.run(cmd, cwd=stage_dir, check=False, env={**os.environ, "CI": "true"})
        _export_results(stage_dir, mutants_out_dir, print_stdout=True)
        if run_proc.returncode != 0:
            return run_proc.returncode
        return evaluate_results(
            mutants_out_dir / "mutmut-cicd-stats.json",
            mutants_out_dir / "mutmut-results.txt",
            repo_root / "scripts" / "mutation_baseline.json",
            update_baseline=args.update_baseline,
        )

    _export_results(stage_dir, mutants_out_dir, print_stdout=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
