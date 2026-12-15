#!/usr/bin/env bash
# Training RAM Guard — phone-hosted (Andronix) environment.
#
# This box has ~7 GB RAM total with ~1.6 GB headroom. Model training plus the
# SakThai gateway share that budget, and Android's low-memory killer can take
# out either one without warning. This guard only WATCHES and reports.
#
# It NEVER kills a training job. A half-finished LoRA run is worth more than
# a tidy memory number, so human decides what gets sacrificed.
#
# Exit codes: 0 = healthy (silent), 1 = low memory (reported), 2 = critical.

set -uo pipefail

STATE_DIR="${STATE_DIR:-${HOME}/.local/state/sakthai-gateway}"
LOG_FILE="${STATE_DIR}/ram-guard.log"
# Below LOW we report; below CRIT we report as critical.
LOW_MB="${LOW_MB:-300}"
CRIT_MB="${CRIT_MB:-120}"

mkdir -p "$STATE_DIR" 2>/dev/null || true

log() {
    printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG_FILE" 2>/dev/null || true
    if [ -f "$LOG_FILE" ]; then
        local lines
        lines=$(wc -l <"$LOG_FILE" 2>/dev/null || echo 0)
        if [ "$lines" -gt 300 ]; then
            tail -n 150 "$LOG_FILE" >"${LOG_FILE}.tmp" 2>/dev/null &&
                mv "${LOG_FILE}.tmp" "$LOG_FILE" 2>/dev/null
        fi
    fi
}

avail_mb=$(awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)
total_mb=$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null)
[ -n "$avail_mb" ] || { log "cannot read /proc/meminfo"; exit 0; }

# Count training processes (torch/peft/trl/deepspeed/accelerate/lora/sft).
trainers=$(ps -eo args 2>/dev/null |
    grep -Ei 'train|sft|lora|torchrun|accelerate|deepspeed|peft|trl' |
    grep -Ev 'grep|ram-guard|gateway_watchdog|train_grpo_t4|ram_guard' |
    wc -l | tr -d ' ')
[ -n "$trainers" ] || trainers=0

# Swap used, if any.
swap_used="n/a"
if awk '/^SwapTotal:/ {exit !($2 > 0)}' /proc/meminfo 2>/dev/null; then
    swap_used=$(awk '/^SwapTotal:/ {t=$2} /^SwapFree:/ {f=$2} END {print int((t-f)/1024)}' \
        /proc/meminfo 2>/dev/null)
    swap_used="${swap_used} MB"
fi

if [ "$avail_mb" -lt "$CRIT_MB" ]; then
    msg="RAM CRITICAL: ${avail_mb} MB available of ${total_mb} MB (swap used: ${swap_used}, ${trainers} training proc(s)). The Android OOM killer may take the gateway or the trainer next. Free RAM or pause the run."
    log "$msg"
    echo "$msg"
    exit 2
fi

if [ "$avail_mb" -lt "$LOW_MB" ]; then
    msg="RAM low: ${avail_mb} MB available of ${total_mb} MB (swap used: ${swap_used}, ${trainers} training proc(s)). The gateway watchdog will not restart the gateway below its own MIN_FREE_MB floor (200 MB by default)."
    log "$msg"
    echo "$msg"
    exit 1
fi

# Healthy: stay silent so the automation has nothing to report.
exit 0
