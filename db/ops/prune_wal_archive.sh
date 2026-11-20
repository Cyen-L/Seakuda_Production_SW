#!/usr/bin/env bash
# prune_wal_archive.sh - keep the WAL archive bounded.
#
# Archived WAL is only useful for rolling forward the base backups we still
# keep, so the deletion floor is the older of two things:
#   * now - KEEP_DAYS
#   * one day before the oldest surviving base backup
# Anything archived before that floor can never be replayed and is deleted.
# Base backups beyond KEEP_BASE complete ones are dropped at the same time, so
# the two retentions stay consistent.
#
# Install:
#   sudo install -m 0755 prune_wal_archive.sh /usr/local/bin/
#
# Cron (root):
#   40 23 * * * /usr/local/bin/prune_wal_archive.sh >> /var/log/pg_prune_wal.log 2>&1
#
# Usage: prune_wal_archive.sh [--dry-run]
# Exit codes: 0 = ok, 1 = refused (no complete base backup) or bad input.
set -uo pipefail

export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

ROOT_DIR="${ROOT_DIR:-/var/backups/postgresql}"
WAL_DIR="${WAL_DIR:-$ROOT_DIR/wal}"
BASE_DIR="${BASE_DIR:-$ROOT_DIR/base}"
KEEP_DAYS="${KEEP_DAYS:-14}"
KEEP_BASE="${KEEP_BASE:-2}"

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 1 ;;
esac

log() { printf '%s %s\n' "$(date -Is)" "$*"; }

[ -d "$WAL_DIR" ] || { log "no WAL archive at $WAL_DIR, nothing to do"; exit 0; }

# --- base backups: keep the newest KEEP_BASE complete ones -------------------
kept=()
while IFS= read -r dir; do
  [ -n "$dir" ] || continue
  if [ ! -f "$dir/backup_manifest" ]; then
    # pg_basebackup writes backup_manifest last; an interrupted run is not a
    # backup. Leave it for check_backup_health.sh to report instead of guessing.
    log "skipping incomplete base backup: $dir"
    continue
  fi
  if [ "${#kept[@]}" -lt "$KEEP_BASE" ]; then
    kept+=("$dir")
  elif [ "$DRY_RUN" -eq 1 ]; then
    log "would remove base backup $dir"
  else
    rm -rf "$dir" && log "removed base backup $dir"
  fi
done < <(find "$BASE_DIR" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort -r)

if [ "${#kept[@]}" -eq 0 ] && [ "${FORCE:-0}" != "1" ]; then
  log "refusing to prune: no complete base backup under $BASE_DIR (set FORCE=1 to override)"
  exit 1
fi

# --- WAL: delete everything archived before the floor ------------------------
floor=$(date -d "-${KEEP_DAYS} days" +%s)
if [ "${#kept[@]}" -gt 0 ]; then
  oldest_day=$(basename "${kept[${#kept[@]}-1]}")
  if base_epoch=$(date -d "$oldest_day 00:00:00" +%s 2>/dev/null); then
    base_epoch=$(( base_epoch - 86400 ))
    [ "$base_epoch" -lt "$floor" ] && floor=$base_epoch
  else
    log "warning: cannot parse base backup date '$oldest_day', using KEEP_DAYS only"
  fi
fi
floor_str=$(date -d "@$floor" +%Y-%m-%dT%H:%M:%S)

before_kb=$(du -sk "$WAL_DIR" | cut -f1)

if [ "$DRY_RUN" -eq 1 ]; then
  victims=$(find "$WAL_DIR" -maxdepth 1 -type f -not -newermt "$floor_str" | wc -l)
  log "dry run: would delete $victims archived WAL segment(s) older than $floor_str"
else
  victims=$(find "$WAL_DIR" -maxdepth 1 -type f -not -newermt "$floor_str" -delete -print | wc -l)
  after_kb=$(du -sk "$WAL_DIR" | cut -f1)
  log "deleted $victims archived WAL segment(s) older than $floor_str, freed $(( (before_kb - after_kb) / 1024 )) MiB"
fi

kept_wal=$(find "$WAL_DIR" -maxdepth 1 -type f | wc -l)
log "kept ${kept_wal} WAL segment(s) ($(du -sh "$WAL_DIR" | cut -f1)) and ${#kept[@]} base backup(s)"
exit 0
