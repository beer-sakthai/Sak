#!/usr/bin/env bash
# Release validation for the Sak MCP image: run the same JSON-RPC session as
# .claude/skills/run-sakthai-agent-v2/driver.py (initialize -> tools/list ->
# learn -> recall) against a container, in a throwaway SAKTHAI_HOME.
#
# Usage: scripts/ci/release_smoke.sh <image-ref>
# Exit 0 when every check passes; on failure writes failure_reason.env (read by
# the CircleCI deploy-marker steps) and exits 1.
set -euo pipefail

image="${1:?usage: release_smoke.sh <image-ref>}"
failures=()

fail() {
  failures+=("$1")
  echo "FAIL: $1" >&2
}

if ! version_out=$(docker run --rm "$image" --version 2>&1); then
  fail "sakthai --version exited non-zero: ${version_out}"
  # Keep the marker file a single, data-only line. Do not copy untrusted image
  # output into a shell-sourced file.
  fail "sakthai --version exited non-zero"
else
  echo "version: ${version_out}"
fi

session='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"learn","arguments":{"value":"release smoke check","kind":"note"}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"recall","arguments":{}}}'

resp=$(printf '%s\n' "$session" | docker run --rm -i -e SAKTHAI_HOME=/tmp/sakthai-smoke "$image" mcp 2>/dev/null || true)

pick() { printf '%s\n' "$resp" | jq -c --argjson id "$1" 'select(.id == $id)' 2>/dev/null | head -n1; }

[ "$(pick 1 | jq -r '.result.serverInfo.name // empty')" = "sakthai" ] || fail "initialize did not report serverInfo.name=sakthai"
[ "$(pick 2 | jq -r '.result.tools | length // 0')" -gt 0 ] 2>/dev/null || fail "tools/list returned no tools"
pick 3 | jq -r '.result.content[0].text // empty' | grep -q "Stored fact" || fail "tools/call learn did not store a fact"
pick 4 | jq -r '.result.content[0].text // empty' | grep -q "release smoke check" || fail "tools/call recall did not read the fact back"

if [ "${#failures[@]}" -gt 0 ]; then
  reason="Release smoke failed: ${failures[*]}"
  printf "FAILURE_REASON=%q\n" "$reason" > failure_reason.env
  printf 'FAILURE_REASON=%s\n' "$reason" > failure_reason.env
  echo "$reason" >&2
  exit 1
fi
echo "OK: release smoke passed for ${image}"
