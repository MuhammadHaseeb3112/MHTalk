#!/usr/bin/env bash
# Nightly PostgreSQL backup (compressed pg_dump) with 7 daily + 4 weekly
# copies, kept on the server AND copied off it. A weekly archive of uploaded
# files (photos, videos, voice notes) is added on Sundays.
#
#   cd ~/mhtalk && bash deploy/backup.sh
#
# Cron (crontab -e), once a night:
#   0 22 * * * cd ~/mhtalk && bash deploy/backup.sh >> ~/backups/backup.log 2>&1
#
# Off-server copy (set one in .env.prod):
#   BACKUP_UPLOAD_URL  Oracle Object Storage "pre-authenticated request" URL with
#                      object-write access (uploaded with curl, nothing to install).
#                      Objects go under daily/, weekly/ and media/ prefixes; the
#                      bucket's lifecycle rules delete daily/ after 7 days,
#                      weekly/ after 28 days and media/ after 30 days
#                      (docs/DEPLOY_ORACLE.md, "Backups").
#   BACKUP_REMOTE      an rclone remote, e.g. oci:mhtalk-backups (rclone deletes
#                      old copies itself with the same retention).
# Optional:
#   BACKUP_HEALTHCHECK_URL  pinged after a successful run (healthchecks.io etc.),
#                           so a missed backup raises an alert.
#
# Restore: deploy/restore.sh (tests a backup in a scratch database by default).
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE="${ENV_FILE:-.env.prod}"
env_value() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '"' || true; }

BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_DAILY="${BACKUP_KEEP_DAILY:-7}"
KEEP_WEEKLY="${BACKUP_KEEP_WEEKLY:-4}"
WEEKLY_DAY="${BACKUP_WEEKLY_DAY:-7}"   # ISO weekday: 7 = Sunday
REMOTE="${BACKUP_REMOTE:-$(env_value BACKUP_REMOTE)}"
UPLOAD_URL="${BACKUP_UPLOAD_URL:-$(env_value BACKUP_UPLOAD_URL)}"
HEALTHCHECK_URL="${BACKUP_HEALTHCHECK_URL:-$(env_value BACKUP_HEALTHCHECK_URL)}"
COMPOSE=(docker compose -f docker-compose.prod.yml --env-file "$ENV_FILE")
# How to run a shell inside the database container (overridable for tests).
if [ -n "${DB_SHELL:-}" ]; then read -r -a DB_SH <<< "$DB_SHELL"; else DB_SH=("${COMPOSE[@]}" exec -T db sh -c); fi
if [ -n "${WEB_SHELL:-}" ]; then read -r -a WEB_SH <<< "$WEB_SHELL"; else WEB_SH=("${COMPOSE[@]}" exec -T web sh -c); fi

log() { echo "[backup $(date '+%F %T')] $*"; }
fail() { log "FAILED: $*" >&2; exit 1; }
trap 'fail "line $LINENO"' ERR

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%F-%H%M)"
DAILY="$BACKUP_DIR/mhtalk-$STAMP.sql.gz"

# 1. Dump. Credentials come from the db container's own environment.
"${DB_SH[@]}" 'pg_dump -U "$POSTGRES_USER" --no-owner --no-privileges "$POSTGRES_DB"' | gzip -6 > "$DAILY.part"

# 2. Verify before keeping it: valid gzip, and pg_dump wrote its end marker
#    (a dump cut short by a crash or a full disk never replaces a good one).
gzip -t "$DAILY.part" || fail "corrupt gzip"
zcat "$DAILY.part" | tail -n 5 | grep -q "PostgreSQL database dump complete" || fail "dump incomplete"
mv "$DAILY.part" "$DAILY"
log "wrote $DAILY ($(du -h "$DAILY" | cut -f1))"

FILES=("daily/$(basename "$DAILY")=$DAILY")

# 3. Weekly copy (Sunday): kept for 4 weeks.
if [ "$(date +%u)" = "$WEEKLY_DAY" ] || [ "${BACKUP_WEEKLY_NOW:-}" = "1" ]; then
  WEEKLY="$BACKUP_DIR/mhtalk-weekly-$(date +%F).sql.gz"
  cp "$DAILY" "$WEEKLY"
  log "weekly copy $WEEKLY"
  FILES+=("weekly/$(basename "$WEEKLY")=$WEEKLY")

  MEDIA="$BACKUP_DIR/mhtalk-media-$(date +%F).tar.gz"
  if "${WEB_SH[@]}" 'tar czf - -C /app/media .' > "$MEDIA.part" 2>/dev/null; then
    mv "$MEDIA.part" "$MEDIA"
    log "wrote $MEDIA ($(du -h "$MEDIA" | cut -f1))"
    FILES+=("media/$(basename "$MEDIA")=$MEDIA")
  else
    rm -f "$MEDIA.part"
    log "media archive skipped (web container not reachable)"
  fi
fi

# 4. Local retention: newest 7 daily, 4 weekly, 2 media archives.
prune() { ls -1t $1 2>/dev/null | tail -n +"$(( $2 + 1 ))" | xargs -r rm -f; }
prune "$BACKUP_DIR/mhtalk-2*.sql.gz" "$KEEP_DAILY"
prune "$BACKUP_DIR/mhtalk-weekly-*.sql.gz" "$KEEP_WEEKLY"
prune "$BACKUP_DIR/mhtalk-media-*.tar.gz" 2

# 5. Off-server copy.
if [ -n "$UPLOAD_URL" ]; then
  for entry in "${FILES[@]}"; do
    name="${entry%%=*}"; path="${entry#*=}"
    curl -fsS --retry 3 --retry-delay 5 -T "$path" "${UPLOAD_URL%/}/$name" || fail "upload of $name"
    log "uploaded $name to Object Storage"
  done
fi
if [ -n "$REMOTE" ]; then
  command -v rclone >/dev/null 2>&1 || fail "BACKUP_REMOTE is set but rclone is not installed (sudo apt install rclone)"
  for entry in "${FILES[@]}"; do
    name="${entry%%=*}"; path="${entry#*=}"
    rclone copyto "$path" "${REMOTE%/}/$name"
  done
  rclone delete --min-age "${KEEP_DAILY}d" "${REMOTE%/}/daily" || true
  rclone delete --min-age "$(( KEEP_WEEKLY * 7 ))d" "${REMOTE%/}/weekly" || true
  rclone delete --min-age 30d "${REMOTE%/}/media" || true
  log "copied to $REMOTE"
fi
if [ -z "$UPLOAD_URL" ] && [ -z "$REMOTE" ]; then
  log "WARNING: no BACKUP_UPLOAD_URL or BACKUP_REMOTE set; backups exist on this server only"
fi

# 6. Dead-man switch: tell the monitor the backup ran.
if [ -n "$HEALTHCHECK_URL" ]; then curl -fsS --retry 3 -m 10 "$HEALTHCHECK_URL" >/dev/null || true; fi
log "done"
