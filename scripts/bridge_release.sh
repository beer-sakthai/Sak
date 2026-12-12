#!/usr/bin/env bash
# One-off, human-run bridge release for the historical tag range (issue #70).
#
# Policy (maintainer decision on issue #70, 2026-12-12): start clean.
# Exactly one bridge release covers the historical range; the remaining
# historical tags stay bare, and every release from the next tag onward is
# created automatically by semantic-tagging.yml / release-from-tag.yml.
#
# The bridge tag predates attest-build-provenance.yml, so it cannot be
# attested retroactively. The note says so explicitly.
#
# Usage:
#   scripts/bridge_release.sh                  # dry run: print the plan
#   scripts/bridge_release.sh --yes            # create the bridge release
#   scripts/bridge_release.sh --tag v2.5.10    # choose the bridge tag
#   scripts/bridge_release.sh --repo owner/name
#
# Requires: git tags fetched, gh CLI installed and authenticated.
set -euo pipefail

EXECUTE=false
TARGET_TAG=""
REPO_SLUG=""
PROVENANCE_CAVEAT="This release is a hand-created bridge over the historical tag range. It predates the build-provenance attestation workflow (.github/workflows/attest-build-provenance.yml) and cannot be attested retroactively."

usage() {
  cat <<USAGE
Usage: scripts/bridge_release.sh [--yes] [--tag TAG] [--repo owner/name]

  --yes   actually create the bridge release (default: dry run)
  --tag   bridge tag (default: the newest tag without a release)
  --repo  target repository (default: the repository of origin)
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes) EXECUTE=true; shift ;;
    --tag)
      [[ $# -ge 2 ]] || { echo "--tag needs a value" >&2; exit 2; }
      TARGET_TAG="$2"; shift 2 ;;
    --tag=*) TARGET_TAG="${1#--tag=}"; shift ;;
    --repo)
      [[ $# -ge 2 ]] || { echo "--repo needs a value" >&2; exit 2; }
      REPO_SLUG="$2"; shift 2 ;;
    --repo=*) REPO_SLUG="${1#--repo=}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -n "${CI:-}" ]]; then
  echo "Refusing to run in CI; the bridge release is a manual, one-off operation." >&2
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
  echo "gh CLI must be installed and authenticated to create a release." >&2
  exit 1
fi

if [[ -z "$REPO_SLUG" ]]; then
  REPO_SLUG="$(gh repo view --json nameWithOwner --jq .nameWithOwner 2>/dev/null || true)"
fi
if [[ -z "$REPO_SLUG" ]]; then
  REPO_SLUG="$(git remote get-url origin 2>/dev/null | sed -E "s#^.*github.com[:/]+##; s#[.]git$##" || true)"
fi
if [[ -z "$REPO_SLUG" ]]; then
  echo "Could not determine the target repository; pass --repo owner/name." >&2
  exit 1
fi

ALL_TAGS="$(git tag -l "v*" --sort=v:refname)"
if [[ -z "$ALL_TAGS" ]]; then
  echo "No v* tags found. Run git fetch --tags first." >&2
  exit 1
fi

RELEASE_TAGS=""
if $HAVE_GH; then
  RELEASE_TAGS="$(gh api "repos/${REPO_SLUG}/releases" --paginate --jq ".[].tag_name" 2>/dev/null || true)"
fi

if [[ -z "$TARGET_TAG" ]]; then
  if ! $HAVE_GH; then
    echo "gh is not authenticated, so existing releases cannot be checked." >&2
    echo "Pass the bridge tag explicitly, for example --tag v2.5.10" >&2
    exit 1
  fi
  while IFS= read -r tag; do
    [[ -z "$tag" ]] && continue
    if ! echo "$RELEASE_TAGS" | grep -qxF "$tag"; then
      TARGET_TAG="$tag"
    fi
  done <<< "$ALL_TAGS"
fi

if [[ -z "$TARGET_TAG" ]]; then
  echo "Every v* tag already has a release; there is nothing to bridge." >&2
  exit 1
fi

if ! git rev-parse --verify --quiet "refs/tags/${TARGET_TAG}" >/dev/null; then
  echo "Tag ${TARGET_TAG} does not exist locally. Run git fetch --tags first." >&2
  exit 1
fi

if $HAVE_GH && echo "$RELEASE_TAGS" | grep -qxF "$TARGET_TAG"; then
  echo "Release ${TARGET_TAG} already exists; nothing to bridge." >&2
  exit 1
fi

FIRST_TAG="$(echo "$ALL_TAGS" | head -n 1)"
BODY="${PROVENANCE_CAVEAT}

Bridge release for the historical range ${FIRST_TAG}..${TARGET_TAG}. The tags in that range carry no individual Release, because the tag stream was a weekly counter derived from commit-message shape rather than a version history. Releases from ${FIRST_TAG} onwards are created automatically, and every release states its build-provenance status.

**Full Changelog**: https://github.com/${REPO_SLUG}/compare/${FIRST_TAG}...${TARGET_TAG}"

if ! $EXECUTE; then
  echo "Dry run. Would create exactly one bridge release:"
  echo "  repository: ${REPO_SLUG}"
  echo "  tag:        ${TARGET_TAG}"
  echo "  range:      ${FIRST_TAG}..${TARGET_TAG}"
  echo "  body:"
  echo "$BODY" | sed "s/^/    /"
  echo "Re-run with --yes to create it."
  exit 0
fi

echo "Creating the bridge release for ${TARGET_TAG} ..."
gh api --method POST "repos/${REPO_SLUG}/releases" \
  -f tag_name="${TARGET_TAG}" \
  -f name="${TARGET_TAG}" \
  -f body="${BODY}" \
  -F generate_release_notes=true >/dev/null
echo "Created release ${TARGET_TAG}."

# GitHub marks the newest published release as latest by publication date,
# not by version. The bridge is published now, so it would displace the
# real newest release. Put latest back on the highest existing version.
LATEST_TAG="$(gh api "repos/${REPO_SLUG}/releases" --paginate --jq ".[].tag_name" | grep -E "^v[0-9]+[.][0-9]+[.][0-9]+$" | sort -V | tail -n 1)"
if [[ -n "$LATEST_TAG" ]]; then
  LATEST_ID="$(gh api "repos/${REPO_SLUG}/releases/tags/${LATEST_TAG}" --jq .id)"
  gh api --method PATCH "repos/${REPO_SLUG}/releases/${LATEST_ID}" -F make_latest=true >/dev/null
  echo "Re-asserted latest on ${LATEST_TAG}."
fi
