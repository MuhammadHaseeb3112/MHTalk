#!/usr/bin/env bash
# Safe nightly maintenance for the Oracle server (run as root by systemd).
# 1. Apply security updates without prompts (never a release upgrade).
# 2. Reboot only if a reboot is needed, today's StockMind and EduMind backups
#    are marked OK, and every running container restarts on its own.
set -uo pipefail

LOG=/var/log/server-maintenance.log
STATUS_DIR=/home/ubuntu/backup-status
TODAY="$(TZ=Asia/Karachi date +%F)"

# Each line goes to the log file and to stdout (systemd puts stdout in the journal).
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$LOG"; }

log "=== maintenance start (PKT date $TODAY) ==="

# --- Step 1: security updates -------------------------------------------
export DEBIAN_FRONTEND=noninteractive
APT_OK=1
if ! apt-get update -q >>"$LOG" 2>&1; then
    log "apt-get update failed"
    APT_OK=0
fi
if [ "$APT_OK" = 1 ]; then
    if command -v unattended-upgrade >/dev/null 2>&1; then
        unattended-upgrade -v >>"$LOG" 2>&1 || APT_OK=0
        UPGRADER="unattended-upgrade"
    else
        apt-get -y -q \
            -o Dpkg::Options::=--force-confdef \
            -o Dpkg::Options::=--force-confold \
            upgrade >>"$LOG" 2>&1 || APT_OK=0
        UPGRADER="apt-get upgrade"
    fi
    if [ "$APT_OK" = 1 ]; then log "updates applied ($UPGRADER)"; else log "updates failed ($UPGRADER)"; fi
fi

# --- Step 2: reboot only when it is safe ---------------------------------
skip() { log "reboot skipped: $*"; log "=== maintenance end ==="; exit 0; }

[ "$APT_OK" = 1 ] || skip "updates did not finish cleanly"
[ -f /var/run/reboot-required ] || skip "no reboot required"

for name in stockmind edumind; do
    f="$STATUS_DIR/$name.ok"
    [ -f "$f" ] || skip "$f is missing"
    grep -q "$TODAY" "$f" || skip "$f does not contain today's date ($TODAY)"
done

if ! command -v docker >/dev/null 2>&1; then skip "docker not found"; fi
BAD="$(docker ps -q | xargs -r docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}' \
       | awk '$2 != "unless-stopped" && $2 != "always" {print $1 "(" ($2 == "" ? "none" : $2) ")"}')"
if [ -n "$BAD" ]; then skip "containers without restart policy: $(echo $BAD)"; fi

log "rebooting: reboot required, backups OK for $TODAY, all containers restart on their own"
log "=== maintenance end ==="
systemctl reboot
