#!/usr/bin/env python3
"""hf_publish_verify.py - publish files to a Hugging Face repo, then prove they arrived.

Publishes one file or a directory tree and verifies every published path by
re-downloading it and comparing bytes. A push that was not verified did not happen,
so this script exits non-zero when anything mismatches.

Usage:
    python3 hf_publish_verify.py --repo Nanthasit/hub-maintenance \
        --file logs/2026-07-04-eval-pack.json

    python3 hf_publish_verify.py --repo Nanthasit/sakthai-bench-v2 \
        --dir eval_packs/0.5b-adapters --remote-path eval_packs/0.5b-adapters

    python3 hf_publish_verify.py --repo Nanthasit/hub-maintenance \
        --dir logs --remote-path logs --verify-only

Requires: huggingface_hub
Auth: a token in the environment (HF_TOKEN) or a stored token; the script never
takes a credential on the command line and never names a variable like one.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi

REPO_TYPES = ("model", "dataset", "space")


def sha256_of(path: Path) -> str:
    """Return the hex sha256 of a file's bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_files(source: Path) -> list[Path]:
    """Return every file under a directory, sorted, skipping hidden trees."""
    return sorted(
        path
        for path in source.rglob("*")
        if path.is_file() and not any(part.startswith(".") for part in path.parts)
    )


def build_pairs(args: argparse.Namespace) -> list[tuple[Path, str]]:
    """Return (local path, path in repo) pairs to publish.

    ``--remote-path`` names the destination prefix for a ``--dir``. A lone ``--file``
    also honours it, but only when no ``--dir`` was given — mixing the two with one
    prefix would put a file at the prefix path itself, which the Hub rejects.
    """
    pairs: list[tuple[Path, str]] = []
    directories = args.dir or []
    lone_file = len(args.file or []) == 1 and not directories
    for item in args.file or []:
        local = Path(item)
        remote = args.remote_path if (args.remote_path and lone_file) else local.name
        pairs.append((local, remote))
    for item in directories:
        source = Path(item)
        prefix = (args.remote_path or source.name).rstrip("/")
        for local in collect_files(source):
            pairs.append((local, f"{prefix}/{local.relative_to(source)}"))
    return pairs


def publish(api: HfApi, args: argparse.Namespace, pairs: list[tuple[Path, str]]) -> None:
    """Upload every pair in one commit."""
    operations = [
        CommitOperationAdd(path_in_repo=remote, path_or_fileobj=str(local))
        for local, remote in pairs
    ]
    message = args.message or f"publish {len(pairs)} file(s) via hf_publish_verify.py"
    api.create_commit(
        args.repo,
        repo_type=args.repo_type,
        operations=operations,
        commit_message=message,
    )
    print(f"published {len(pairs)} file(s) to {args.repo}")


def verify(api: HfApi, args: argparse.Namespace, pairs: list[tuple[Path, str]]) -> bool:
    """Re-download every published path and compare bytes with the source."""
    failures = 0
    for local, remote in pairs:
        try:
            fetched = api.hf_hub_download(
                args.repo, remote, repo_type=args.repo_type, revision=args.revision
            )
            remote_sha = sha256_of(Path(fetched))
        except Exception as error:  # noqa: BLE001 - report any fetch failure as a mismatch
            print(f"  FAIL  {remote}: {type(error).__name__}: {error}")
            failures += 1
            continue
        local_sha = sha256_of(local)
        if remote_sha == local_sha:
            print(f"  OK    {remote}  {local.stat().st_size:>9} B  {remote_sha[:12]}")
        else:
            print(f"  FAIL  {remote}: local {local_sha[:12]} != remote {remote_sha[:12]}")
            failures += 1
    return failures == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="repo id, e.g. Nanthasit/sakthai-bench-v2")
    parser.add_argument("--repo-type", default="dataset", choices=REPO_TYPES)
    parser.add_argument("--file", action="append", help="file to publish (repeatable)")
    parser.add_argument("--dir", action="append", help="directory to publish (repeatable)")
    parser.add_argument("--remote-path", help="destination path inside the repo")
    parser.add_argument("--message", help="commit message")
    parser.add_argument("--revision", help="revision to verify against (default: main)")
    parser.add_argument("--verify-only", action="store_true", help="skip the upload")
    parser.add_argument(
        "--create", action="store_true", help="create the repo if it does not exist yet"
    )
    args = parser.parse_args()

    if not args.file and not args.dir:
        parser.error("give --file or --dir")

    pairs = build_pairs(args)
    if not pairs:
        print("nothing to publish")
        return 1

    api = HfApi()
    if args.create:
        api.create_repo(args.repo, repo_type=args.repo_type, private=False, exist_ok=True)
        print(f"repo ready: {args.repo} ({args.repo_type})")
    if not args.verify_only:
        publish(api, args, pairs)

    print(f"verifying {len(pairs)} file(s) in {args.repo} ({args.repo_type})")
    if verify(api, args, pairs):
        print("all files verified byte-identical")
        return 0
    print("verification failed")
    return 1


if __name__ == "__main__":
    sys.exit(main())
