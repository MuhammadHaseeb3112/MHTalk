#!/usr/bin/env bash
# Restore a MHTalk database backup made by deploy/backup.sh.
#
# Safe by default: without --into-production the backup is restored into a
# scratch database, checked (row counts next to the live database) and dropped
# again. Run this every month or two so you know the backups really work.
#
#   cd ~/mhtalk
#   bash deploy/restore.sh latest                      # test the newest backup
#   bash deploy/restore.sh ~/backups/mhtalk-2026-12-12-2200.sql.gz
#   bash deploy/restore.sh https://.../mhtalk-....sql.gz   # a downloaded copy
#
# Real restore (replaces the live data; asks you to type RESTORE):
#   bash deploy/restore.sh ~/backups/mhtalk-<date>.sql.gz --into-production
#
# A real restore first takes a safety backup of the current database
# (~/backups/mhtalk-before-restore-<time>.sql.gz), stops the web and scheduler
# containers, restores, runs migrations and starts them again.
#
# Uploaded files (photos, voice notes) are restored separately:
#   docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T web \
#     tar xzf - -C /app/media < ~/backups/mhtalk-media-<date>.tar.gz
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE="${ENV_FILE:-.env.prod}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
COMPOSE=(docker compose -f docker-compose.prod.yml --env-file "$ENV_FILE")
if [ -n "${DB_SHELL:-}" ]; then read -r -a DB_SH <<< "$DB_SHELL"; else DB_SH=("${COMPOSE[@]}" exec -T db sh -c); fi
SCRATCH_DB="${RESTORE_SCRATCH_DB:-mhtalk_restore_check}"
TABLES=(users contacts chat_rooms participants messages attachments calls statuses)

log() { echo "[restore $(date '+%F %T')] $*"; }
die() { echo "[restore] ERROR: $*" >&2; exit 1; }

SOURCE="${1:-}"
MODE="check"
[ "${2:-}" = "--into-production" ] && MODE="production"
[ -n "$SOURCE" ] || die "usage: bash deploy/restore.sh <latest|file.sql.gz|URL> [--into-production]"

# Resolve the backup file.
TMP_DOWNLOAD=""
cleanup() { if [ -n "$TMP_DOWNLOAD" ]; then rm -f "$TMP_DOWNLOAD"; fi; }
trap cleanup EXIT
case "$SOURCE" in
  latest)
    FILE="$(ls -1t "$BACKUP_DIR"/mhtalk-2*.sql.gz 2>/dev/null | head -n1 || true)"
    [ -n "$FILE" ] || die "no backups in $BACKUP_DIR"
    ;;
  http://*|https://*)
    TMP_DOWNLOAD="$(mktemp --suffix=.sql.gz)"
    curl -fsS --retry 3 -o "$TMP_DOWNLOAD" "$SOURCE" || die "download failed"
    FILE="$TMP_DOWNLOAD"
    ;;
  *) FILE="$SOURCE" ;;
esac
[ -f "$FILE" ] || die "file not found: $FILE"
gzip -t "$FILE" || die "$FILE is not a valid .gz file"
zcat "$FILE" | tail -n 5 | grep -q "PostgreSQL database dump complete" || die "$FILE is an incomplete dump"
log "using $FILE ($(du -h "$FILE" | cut -f1))"

db() { "${DB_SH[@]}" "$1"; }
# Row counts of the main tables in database $1 (one "table count" per line).
counts() {
  local query=""
  for table in "${TABLES[@]}"; do
    query+="SELECT '$table', CASE WHEN to_regclass('public.$table') IS NULL THEN -1 ELSE (SELECT count(*) FROM public.$table) END UNION ALL "
  done
  query="${query% UNION ALL }"
  db "psql -U \"\$POSTGRES_USER\" -d $1 -At -F ' ' -c \"$query\""
}

if [ "$MODE" = "check" ]; then
  log "restoring into scratch database '$SCRATCH_DB' (live data is not touched)"
  db "dropdb -U \"\$POSTGRES_USER\" --if-exists $SCRATCH_DB 2>/dev/null; createdb -U \"\$POSTGRES_USER\" $SCRATCH_DB"
  zcat "$FILE" | db "psql -U \"\$POSTGRES_USER\" -d $SCRATCH_DB -q -v ON_ERROR_STOP=1 >/dev/null" \
    || { db "dropdb -U \"\$POSTGRES_USER\" --if-exists $SCRATCH_DB"; die "restore failed (scratch database dropped)"; }
  echo
  printf "%-14s %12s %12s\n" "table" "backup" "live now"
  paste -d' ' <(counts "$SCRATCH_DB") <(counts "\$POSTGRES_DB" | cut -d' ' -f2) \
    | while read -r table backup live; do printf "%-14s %12s %12s\n" "$table" "$backup" "$live"; done
  echo
  missing="$(counts "$SCRATCH_DB" | awk '$2 == -1 {print $1}')"
  db "dropdb -U \"\$POSTGRES_USER\" --if-exists $SCRATCH_DB"
  [ -z "$missing" ] || die "tables missing from the backup: $missing"
  log "OK: the backup restores cleanly. (Live counts may be higher: rows added since the backup.)"
  exit 0
fi

# ---------------------------------------------------------------- production
echo "This REPLACES the live MHTalk database with: $FILE"
if [ "${RESTORE_CONFIRM:-}" != "RESTORE" ]; then
  read -r -p "Type RESTORE to continue: " answer
  [ "$answer" = "RESTORE" ] || die "cancelled"
fi

mkdir -p "$BACKUP_DIR"
SAFETY="$BACKUP_DIR/mhtalk-before-restore-$(date +%F-%H%M%S).sql.gz"
db 'pg_dump -U "$POSTGRES_USER" --no-owner --no-privileges "$POSTGRES_DB"' | gzip > "$SAFETY"
log "safety backup of the current data: $SAFETY"

STOPPED=0
if [ -z "${DB_SHELL:-}" ]; then
  "${COMPOSE[@]}" stop web scheduler >/dev/null && STOPPED=1
  log "stopped web + scheduler"
fi
restart() {
  if [ "$STOPPED" = "1" ]; then
    "${COMPOSE[@]}" start web scheduler >/dev/null
    log "started web + scheduler"
  fi
}

reset_sql='SET client_min_messages = warning; DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
if ! { db "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -q -v ON_ERROR_STOP=1 -c '$reset_sql'" \
      && zcat "$FILE" | db 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -q -v ON_ERROR_STOP=1 >/dev/null'; }; then
  log "restore FAILED; putting the safety backup back"
  db "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -q -c '$reset_sql'"
  zcat "$SAFETY" | db 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -q >/dev/null'
  restart
  die "restore failed; the previous data was put back"
fi

if [ "$STOPPED" = "1" ]; then
  "${COMPOSE[@]}" run --rm --no-deps web python manage.py migrate --noinput >/dev/null
  log "migrations applied"
fi
restart
counts "\$POSTGRES_DB" | while read -r table n; do printf "  %-14s %10s\n" "$table" "$n"; done
log "done. If something looks wrong, restore the safety backup: bash deploy/restore.sh $SAFETY --into-production"
