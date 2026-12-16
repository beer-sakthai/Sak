#!/usr/bin/env bash
# SakThai Gateway Watchdog — phone-hosted (Andronix) environment.
#
# Why this exists: this box has NO systemd, NO cron, NO tmux. The only
# scheduler available is the OpenCode `automation` tool. During model training
# the gateway is a prime OOM-kill candidate (Android's low-memory killer +
# ~1.6 GB RAM headroom), and the phone can suspend/reclaim processes freely.
#
# Behavior:
#   - If /health answers 200 AND reports auth_configured=true, do nothing
#     (quiet, cheap).
#   - If /health answers 200 but auth_configured=false, the gateway is
#     fail-closed: only /health is served and every API route answers 401.
#     Restarting cannot fix that (the token is missing, not the process), so
#     report it and leave the process alone.
#   - If /health answers 200 but auth_configured is unknown, report unhealthy.
#   - If /health fails, check whether a gateway process still exists.
#       * process alive but unhealthy -> leave it alone (it may be booting)
#       * no process               -> restart it, detached, with the repo venv
#   - Never restart more than once per invocation; never loop.
#   - Writes a small rotating log under $STATE_DIR so failures are diagnosable.
#
# Deliberately does NOT manage the bearer token: SAKTHAI_GATEWAY_TOKEN is read
# from the environment by the gateway itself. This script passes the ambient
# environment through, so whatever `sakthai web setup` persisted is honored.
#
# Exit codes: 0 = healthy or recovered, 1 = unhealthy and could not recover,
#             2 = process healthy but no bearer token (API is fail-closed).

set -uo pipefail

REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
GATEWAY_HOST="${GATEWAY_HOST:-127.0.0.1}"
GATEWAY_PORT="${GATEWAY_PORT:-8080}"
HEALTH_URL="http://${GATEWAY_HOST}:${GATEWAY_PORT}/health"
STATE_DIR="${STATE_DIR:-${HOME}/.local/state/sakthai-gateway}"
LOG_FILE="${STATE_DIR}/watchdog.log"
STATE_FILE="${STATE_DIR}/last_restart"
PID_FILE="${STATE_DIR}/gateway.pid"
# Cooldown after a restart so a crash-loop cannot spin the CPU.
COOLDOWN_SECONDS="${COOLDOWN_SECONDS:-120}"
# Never let the watchdog push the box into swap/OOM while training runs.
MIN_FREE_MB="${MIN_FREE_MB:-200}"

mkdir -p "$STATE_DIR" 2>/dev/null || true

log() {
    local msg="[$(date -u +%FT%TZ)] $*"
    printf '%s\n' "$msg" >>"$LOG_FILE" 2>/dev/null || true
    # Keep the log small; this box has 6.5 GB free on a 105 GB disk.
    if [ -f "$LOG_FILE" ]; then
        local lines
        lines=$(wc -l <"$LOG_FILE" 2>/dev/null || echo 0)
        if [ "$lines" -gt 500 ]; then
            tail -n 250 "$LOG_FILE" >"${LOG_FILE}.tmp" 2>/dev/null &&
                mv "${LOG_FILE}.tmp" "$LOG_FILE" 2>/dev/null
        fi
    fi
}

free_mb() {
    local avail
    avail=$(awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)
    echo "${avail:-0}"
}

check_auth() {
    local auth_configured python
    # A 200 on /health is not enough: the gateway also reports whether a
    # bearer token is configured. Without one it fails closed and answers 401
    # on every API route, which a status-code-only probe cannot see.
    if command -v jq >/dev/null 2>&1; then
        auth_configured=$(printf '%s' "$1" | jq -r \
            'if type == "object" and .auth_configured == true then "true"
             elif type == "object" and .auth_configured == false then "false"
             else "unknown" end' 2>/dev/null) || auth_configured="unknown"
    else
        python="${REPO_ROOT}/.venv/bin/python"
        [ -x "$python" ] || python="$(command -v python3 || true)"
        auth_configured=$(printf '%s' "$1" | "$python" -c \
            'import json, sys
data = json.load(sys.stdin)
value = data.get("auth_configured") if isinstance(data, dict) else None
print("true" if value is True else "false" if value is False else "unknown")' \
            2>/dev/null) || auth_configured="unknown"
    fi
    if [ "$auth_configured" = "false" ]; then
        log "healthy process but NO bearer token configured — the API is fail-closed (every route returns 401). Run 'sak web regen-token' and restart the gateway; not restarting, the token is missing, not the process."
        return 2
    fi
    if [ "$auth_configured" != "true" ]; then
        log "unhealthy: gateway auth_configured is unknown"
        return 1
    fi
    return 0
}

health_body=""
if health_body=$(curl -fsS --max-time 8 "$HEALTH_URL" 2>/dev/null); then
    check_auth "$health_body"
    exit $?
fi

# Unhealthy. Is a gateway process still around?
if pgrep -f "sakthai gateway serve" >/dev/null 2>&1 ||
    pgrep -f "serve_gateway.py" >/dev/null 2>&1; then
    log "unhealthy but a gateway process exists; not restarting (may be booting)"
    exit 1
fi

# No process: restart, but respect a cooldown from a previous attempt.
# STATE_FILE holds "<epoch-seconds> <pid>" of the last restart we performed.
now=$(date +%s)
if [ -f "$STATE_FILE" ]; then
    last=$(awk '{print $1}' "$STATE_FILE" 2>/dev/null || echo 0)
    if [ "$last" -gt 0 ] && [ $((now - last)) -lt "$COOLDOWN_SECONDS" ]; then
        log "down, but restarted $((now - last))s ago (cooldown ${COOLDOWN_SECONDS}s); skipping"
        exit 1
    fi
fi

avail=$(free_mb)
if [ "$avail" -lt "$MIN_FREE_MB" ]; then
    log "down, but only ${avail} MB RAM available (< ${MIN_FREE_MB} MB); not restarting"
    exit 1
fi

cd "$REPO_ROOT" || {
    log "cannot cd to ${REPO_ROOT}"
    exit 1
}

PY="${REPO_ROOT}/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
    log "no python interpreter found"
    exit 1
fi

mkdir -p "$STATE_DIR"
setsid nohup env PYTHONPATH="${REPO_ROOT}/personas" \
    "$PY" "${REPO_ROOT}/scripts/serve_gateway.py" \
    --host "$GATEWAY_HOST" --port "$GATEWAY_PORT" \
    >>"${STATE_DIR}/gateway.out" 2>&1 &
echo $! >"$PID_FILE"
printf '%s %s\n' "$now" "$!" >"$STATE_FILE"

# Give it a moment, then confirm it came up.
for _ in 1 2 3 4 5 6 7 8 9 10; do
    sleep 2
    if health_body=$(curl -fsS --max-time 8 "$HEALTH_URL" 2>/dev/null); then
        if check_auth "$health_body"; then
            log "gateway was down; restarted (pid $(cat "$PID_FILE" 2>/dev/null)) and now healthy"
            exit 0
        else
            exit $?
        fi
    fi
done

log "gateway was down; restart did not become healthy within 20s"
exit 1
