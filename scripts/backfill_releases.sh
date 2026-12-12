#!/usr/bin/env bash
# Bulk back-fill of GitHub Releases for historical v* tags that carry none.
#
# This is the REJECTED alternative to the policy decided on issue #70
# (2026-12-12): start clean, with exactly one bridge release covering the
# historical range. The script stays in the tree for the record, and it
# refuses to run unless --override-policy is passed, so the decided
# policy cannot be bypassed by accident.
#
# Prefer scripts/bridge_release.sh, which creates one bridge release at
# the newest bare tag instead of one release per tag.
#
# Usage:
#   scripts/backfill_releases.sh                     # dry run: list candidates
#   scripts/backfill_releases.sh --yes               # refused without the override
#   scripts/backfill_releases.sh --yes --override-policy   # the rejected path
#
# NEVER run automatically or in CI.
set -euo pipefail

EXECUTE=false
POLICY_OVERRIDE=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes) EXECUTE=true; shift ;;
    --override-policy) POLICY_OVERRIDE=true; shift ;;
    -h|--help)
      sed -n "2,19p" "$0" | sed "s/^# \{0,1\}//"
      exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if ! $POLICY_OVERRIDE; then
  cat >&2 <<'POLICY'
The policy decided on issue #70 (2026-12-12) is: start clean.

Historical tags stay bare. Exactly one bridge release covers the range,
created by scripts/bridge_release.sh. A bulk back-fill is not the policy.

To run this rejected path anyway, pass --override-policy as well.
POLICY
  exit 3
fi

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
done < <(git tag -l "v*" --sort=v:refname)

if $EXECUTE; then
  echo "Done. Created ${created} release(s)."
else
  echo "Dry run: ${candidates} candidate tag(s). Re-run with --yes --override-policy to create releases."
fi
