#!/usr/bin/env bash
# base_backup_if_due.sh - catch up a weekly pg_basebackup that was skipped.
#
# The weekly job (59 23 * * 0) only fires while the server is up. A shutdown
# over a Sunday silently costs a whole week of physical backup, so this guard
# runs daily and takes a base backup only when the newest one is at least
# MAX_AGE_D days old. On a normal week it always skips, and because the
# threshold matches the weekly cadence it never doubles up with the Sunday run.
#
# Install:
#   sudo install -m 0755 base_backup_if_due.sh /usr/local/bin/
# Cron (root), daily - keep the weekly line as the primary schedule:
#   30 23 * * * /usr/local/bin/base_backup_if_due.sh >> /var/log/pg_basebackup.log 2>&1
#
# Exit codes: 0 = skipped or backed up, 1 = backup failed, 2 = wrong user.
set -euo pipefail

export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

BASE_DIR="${BASE_DIR:-/var/backups/postgresql/base}"
MAX_AGE_D="${MAX_AGE_D:-8}"

if [ "$(id -u)" -ne 0 ] && [ "$(id -un)" != "postgres" ]; then
  echo "run as root or postgres (cron does this)" >&2
  exit 2
fi

as_postgres() {
  if [ "$(id -un)" = "postgres" ]; then "$@"; else sudo -n -u postgres "$@"; fi
}

# newest directory named YYYY-MM-DD; anything else in the tree is ignored
latest=$(find "$BASE_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null \
  | sort | tail -1)
case "$latest" in
  [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
  *) latest="" ;;
esac

if [ -z "$latest" ]; then
  echo "[$(date -Is)] no dated base backup in $BASE_DIR"
  age_d="$MAX_AGE_D"
else
  base_epoch=$(date -d "$latest" +%s)
  age_d=$(( ( $(date +%s) - base_epoch ) / 86400 ))
fi

if [ "$age_d" -lt "$MAX_AGE_D" ]; then
  echo "[$(date -Is)] newest base backup is ${age_d}d old (< ${MAX_AGE_D}d): skip"
  exit 0
fi

today=$(date +%F)
if [ -d "$BASE_DIR/$today" ]; then
  echo "[$(date -Is)] $BASE_DIR/$today already exists: skip"
  exit 0
fi

echo "[$(date -Is)] newest base backup is ${age_d}d old (>= ${MAX_AGE_D}d): running pg_basebackup"
as_postgres mkdir -p "$BASE_DIR"
if ! as_postgres pg_basebackup -D "$BASE_DIR/$today" -Ft -z -P; then
  # a half-written directory would look like a fresh backup to both this guard
  # and check_backup_health.sh, which only look at the directory name
  as_postgres rm -rf "$BASE_DIR/$today"
  echo "[$(date -Is)] pg_basebackup FAILED; removed partial $BASE_DIR/$today" >&2
  exit 1
fi
echo "[$(date -Is)] base backup ok: $BASE_DIR/$today ($(du -sh "$BASE_DIR/$today" | cut -f1))"
