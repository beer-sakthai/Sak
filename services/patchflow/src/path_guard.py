"""Repository path confinement helpers for PatchFlow file operations."""

from __future__ import annotations

from pathlib import Path


def resolve_in_repo(repo_root: Path, rel_path: str) -> Path:
    """Resolve ``rel_path`` inside ``repo_root`` and reject traversal or escapes.

    Raises:
        ValueError: If ``rel_path`` is empty, contains null bytes, is absolute,
            resolves to ``repo_root`` itself, or escapes ``repo_root`` via ``..``
            or symlinks.
    """
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("Target path must be a non-empty relative path.")
    if "\x00" in rel_path:
        raise ValueError("Target path must not contain null bytes.")

    candidate = Path(rel_path)
    if candidate.is_absolute():
        raise ValueError(f"Absolute target path is not allowed: {rel_path!r}")

    root = Path(repo_root).resolve()
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"Target path escapes repository root: {rel_path!r}")
    if resolved == root:
        raise ValueError(f"Target path must refer to a file inside repository root: {rel_path!r}")
    return resolved
