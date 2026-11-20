#!/usr/bin/env bash
# install_backup_checks.sh - install the backup health check, restore drill, the
# base-backup catch-up guard and the WAL archive pruner, plus their cron entries.
# Idempotent; does not restart PostgreSQL.
#
# Run on seakuda-production-server:
#   sudo bash install_backup_checks.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root: sudo bash $0" >&2; exit 1; }

HERE=$(cd "$(dirname "$0")" && pwd)
install -m 0755 "$HERE/check_backup_health.sh" /usr/local/bin/check_backup_health.sh
install -m 0755 "$HERE/restore_drill.sh" /usr/local/bin/restore_drill.sh
install -m 0755 "$HERE/sync_backup_offsite.sh" /usr/local/bin/sync_backup_offsite.sh
install -m 0755 "$HERE/base_backup_if_due.sh" /usr/local/bin/base_backup_if_due.sh
install -m 0755 "$HERE/prune_wal_archive.sh" /usr/local/bin/prune_wal_archive.sh

add_cron_line() {
  local line="$1" marker="$2"
  { crontab -l 2>/dev/null | grep -Fv "$marker" || true; echo "$line"; } | crontab -
}

add_cron_line '20 * * * * /usr/local/bin/check_backup_health.sh >> /var/log/pg_backup_health.log 2>&1' 'check_backup_health.sh'
add_cron_line '17 3 1 * * /usr/local/bin/restore_drill.sh >> /var/log/pg_restore_drill.log 2>&1' 'restore_drill.sh'
add_cron_line '30 23 * * * /usr/local/bin/base_backup_if_due.sh >> /var/log/pg_basebackup.log 2>&1' 'base_backup_if_due.sh'
add_cron_line '40 23 * * * /usr/local/bin/prune_wal_archive.sh >> /var/log/pg_prune_wal.log 2>&1' 'prune_wal_archive.sh'

for log in /var/log/pg_backup_health.log /var/log/pg_restore_drill.log \
           /var/log/pg_basebackup.log /var/log/pg_prune_wal.log; do
  [ -e "$log" ] || install -m 0640 -o root -g adm /dev/null "$log"
  chgrp adm "$log" 2>/dev/null || true
  chmod 0640 "$log"
done

# manual base backups and the catch-up guard can run as postgres, and they log
# here too; root's cron keeps writing it either way
chown postgres:adm /var/log/pg_basebackup.log

echo "installed; current root crontab:"
crontab -l
