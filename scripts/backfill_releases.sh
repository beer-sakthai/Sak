#!/usr/bin/env bash
# One-off, human-run back-fill of GitHub Releases for historical v* tags that
# carry no Release (issue #70). NEVER run automatically or in CI.
#
# Usage:
#   scripts/backfill_releases.sh          # dry run: show which tags would get a release
#   scripts/backfill_releases.sh --yes    # create the missing releases
#
# Run `git fetch --tags` first so every historical tag is visible locally.
# Each created release is annotated: the tag predates the build-provenance
# attestation workflow and cannot be attested retroactively.
set -euo pipefail

EXECUTE=false
for arg in "${@}"; do
  case "$arg" in
    --yes) EXECUTE=true ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

if [[ -n "${CI:-}" ]]; then
  echo "Refusing to run in CI; this back-fill is a manual, one-off operation." >&2
  exit 1
fi
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "Not inside a git repository." >&2
  exit 1
fi

HAVE_GH=true
if ! command -v gh >/dev/null 2>&1 || ! gh auth status >/dev/null 2>&1; then
  HAVE_GH=false
fi
if $EXECUTE && ! $HAVE_GH; then
  echo "gh CLI must be installed and authenticated to create releases." >&2
  exit 1
fi

NOTE="This release was back-filled for a historical tag. It predates the build-provenance attestation workflow (see attest-build-provenance.yml) and cannot be attested retroactively."

candidates=0
created=0
while IFS= read -r tag; do
  [[ -z "$tag" ]] && continue
  if $HAVE_GH && gh release view "$tag" >/dev/null 2>&1; then
    continue
  fi
  candidates=$((candidates + 1))
  if $EXECUTE; then
    echo "Creating release for ${tag} ..."
    gh release create "$tag" --title "$tag" --notes "$NOTE" --verify-tag
    created=$((created + 1))
  elif $HAVE_GH; then
    echo "[dry-run] would create release for ${tag}"
  else
    echo "[dry-run] candidate ${tag} (cannot check existing release without gh auth)"
  fi
done < <(git tag -l 'v*' --sort=v:refname)

if $EXECUTE; then
  echo "Done. Created ${created} release(s)."
else
  echo "Dry run: ${candidates} candidate tag(s). Re-run with --yes to create releases."
fi
