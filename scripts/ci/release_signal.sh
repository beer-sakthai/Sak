#!/usr/bin/env bash
# Send a release-validation signal to CircleCI Deploys (custom provider).
#
# Usage: scripts/ci/release_signal.sh <triggered|resolved> <component> <env> <version>
# Needs env: CIRCLECI_DEPLOY_HOOK_SECRET (org webhook secret, Org > Deploys >
# Webhook secrets) and CIRCLECI_DEPLOY_ORG_ID (the id in the hook URL).
# Never fails the job: a monitoring hiccup must not mask the real result.
set -uo pipefail

transition="${1:?transition}"; component="${2:?component}"; env_name="${3:?env}"; version="${4:?version}"
transition="${1:?transition}"
component="${2:?component}"
env_name="${3:?env}"
version="${4:?version}"

if [ -z "${CIRCLECI_DEPLOY_HOOK_SECRET:-}" ] || [ -z "${CIRCLECI_DEPLOY_ORG_ID:-}" ]; then
  echo "release_signal: CIRCLECI_DEPLOY_HOOK_SECRET / CIRCLECI_DEPLOY_ORG_ID not set; skipping" >&2
  exit 0
fi

payload=$(python3 - "$component" "$env_name" "$version" "$transition" <<'PY'
import json, sys
c, e, v, t = sys.argv[1:5]
print(json.dumps({"provider": "custom", "component_name": c, "env": e, "version": v,
                  "signal_name": "release-smoke", "alert_transition": t}))
PY
)

hdr=$(mktemp); chmod 600 "$hdr"; trap 'rm -f "$hdr"' EXIT
printf 'Authorization: Bearer %s\n' "$CIRCLECI_DEPLOY_HOOK_SECRET" > "$hdr"

code=$(curl -sS -m 20 -o /dev/null -w '%{http_code}' -X POST -H @"$hdr" -H 'Content-Type: application/json' \
  --data "$payload" "https://circleci.com/api/v3/deploy/hooks/${CIRCLECI_DEPLOY_ORG_ID}/validate" || echo "000")
payload="$(python3 - "$component" "$env_name" "$version" "$transition" <<'PY'
import json, sys
c, e, v, t = sys.argv[1:5]
print(json.dumps({"provider": "custom", "component_name": c, "env": e, "version": v,
                  "signal_name": "release-smoke", "alert_transition": t}))
PY
)"

hdr="$(mktemp)"
chmod 600 "$hdr"
trap 'rm -f "$hdr"' EXIT
printf 'Authorization: Bearer %s\n' "$CIRCLECI_DEPLOY_HOOK_SECRET" > "$hdr"

code="$(curl -sS -m 20 -o /dev/null -w '%{http_code}' -X POST -H @"$hdr" -H 'Content-Type: application/json' \
  --data "$payload" "https://circleci.com/api/v3/deploy/hooks/${CIRCLECI_DEPLOY_ORG_ID}/validate" || echo "000")"
echo "release_signal: ${transition} for ${component}@${version} (${env_name}) -> HTTP ${code}"
exit 0
