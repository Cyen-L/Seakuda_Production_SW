#!/usr/bin/env bash
# deploy_ops.sh - one-shot ops setup for production_db (Ubuntu + PostgreSQL 18)
#   1) nightly pg_dump backup + 14-day retention
#   2) WAL archiving (PITR) + weekly base backup
#   3) monitoring: pg_stat_statements + slow-query log
#   4) backup health check + monthly restore drill (separate, idempotent):
#        sudo bash db/ops/install_backup_checks.sh
#
# Self-contained: it writes the backup script itself, no second file needed.
#
# On the server:
#   sudo bash deploy_ops.sh
#
# Idempotent: ALTER SYSTEM overwrites keys; cron entries are de-duplicated.
# Performs ONE PostgreSQL restart. Safe to re-run.

set -euo pipefail

DB="production_db"
ROOT_DIR="/var/backups/postgresql"
DUMP_DIR="$ROOT_DIR/$DB"
WAL_DIR="$ROOT_DIR/wal"
BASE_DIR="$ROOT_DIR/base"

[[ $EUID -eq 0 ]] || { echo "Run as root:  sudo bash deploy_ops.sh"; exit 1; }

pgq() { sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d "$DB" -q -c "$1"; }

echo "== 1/7 directories =="
mkdir -p "$DUMP_DIR" "$WAL_DIR" "$BASE_DIR"
chown -R postgres:postgres "$ROOT_DIR"

echo "== 2/7 write backup script =="
cat > /usr/local/bin/backup_production_db.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
BACKUP_DIR="/var/backups/postgresql/production_db"
KEEP_DAYS=14
DATABASES="${DATABASES:-production_db metabase_app}"
mkdir -p "$BACKUP_DIR"
STAMP="$(date +%F_%H%M)"
as_postgres() {
  if [ "$(id -un)" = "postgres" ]; then
    "$@"
  else
    sudo -u postgres "$@"
  fi
}
for DB in $DATABASES; do
  exists=$(as_postgres psql -X -A -t -c \
    "SELECT 1 FROM pg_database WHERE datname = '$DB'" | tr -d '[:space:]')
  if [ "$exists" != "1" ]; then
    echo "[$(date -Is)] skip $DB (database not found)"
    continue
  fi
  OUT="$BACKUP_DIR/${DB}_${STAMP}.dump"
  as_postgres pg_dump -Fc -d "$DB" -f "$OUT"
  find "$BACKUP_DIR" -name "${DB}_*.dump" -type f -mtime +"$KEEP_DAYS" -delete
  echo "[$(date -Is)] backup ok: $OUT ($(du -h "$OUT" | cut -f1))"
done
EOF
chmod 0755 /usr/local/bin/backup_production_db.sh

echo "== 3/7 cron entries =="
add_cron() {  # $1 = full cron line, $2 = unique marker used to replace any old entry
  local line="$1" marker="$2"
  { crontab -l 2>/dev/null | grep -Fv "$marker" || true; echo "$line"; } | crontab -
}
add_cron "59 23 * * * /usr/local/bin/backup_production_db.sh >> /var/log/pg_backup.log 2>&1" "backup_production_db.sh"
# marker must not be plain "pg_basebackup": the catch-up guard installed by
# install_backup_checks.sh logs to /var/log/pg_basebackup.log and would be
# deleted by this de-duplication.
add_cron "59 23 * * 0 sudo -u postgres pg_basebackup -D $BASE_DIR/\$(date +\%F) -Ft -z -P >> /var/log/pg_basebackup.log 2>&1" "pg_basebackup -D"

echo "== 4/7 detect pg_stat_statements library =="
MON=0
if ls /usr/lib/postgresql/*/lib/pg_stat_statements.so >/dev/null 2>&1; then
  MON=1; echo "found"
else
  echo "NOT found -> will skip monitoring preload."
  echo "            install then re-run:  sudo apt install postgresql-contrib-18"
fi

echo "== 5/7 apply settings (ALTER SYSTEM) =="
pgq "ALTER SYSTEM SET archive_mode = 'on';"
pgq "ALTER SYSTEM SET archive_command = 'test ! -f $WAL_DIR/%f && cp %p $WAL_DIR/%f';"
# 300s archived a 16MB segment every 5 min for ~40KB of real WAL and filled the
# disk in 6 weeks (2026-11-18); 1800s keeps RPO at 30 min for 1/6 the space.
pgq "ALTER SYSTEM SET archive_timeout = '1800s';"
pgq "ALTER SYSTEM SET log_min_duration_statement = '500ms';"
if [[ $MON -eq 1 ]]; then
  pgq "ALTER SYSTEM SET shared_preload_libraries = 'pg_stat_statements';"
  pgq "ALTER SYSTEM SET pg_stat_statements.track = 'all';"
fi

echo "== 6/7 restart postgresql =="
systemctl restart postgresql
sleep 3

echo "== 7/7 extension + first backup + verify =="
if [[ $MON -eq 1 ]]; then
  pgq "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;"
fi
# run as root: it sudo's to postgres internally
/usr/local/bin/backup_production_db.sh

echo "-- settings --"
sudo -u postgres psql -X -d "$DB" -c "SELECT name, setting FROM pg_settings WHERE name IN ('archive_mode','archive_command','archive_timeout','log_min_duration_statement') ORDER BY name;"
echo "-- extensions --"
sudo -u postgres psql -X -d "$DB" -c "SELECT extname FROM pg_extension ORDER BY 1;"
echo "-- archiver --"
sudo -u postgres psql -X -d "$DB" -c "SELECT archived_count, failed_count FROM pg_stat_archiver;"
echo "-- backups --"
ls -lh "$DUMP_DIR"
echo "== done =="
