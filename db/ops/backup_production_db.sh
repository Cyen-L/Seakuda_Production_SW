#!/usr/bin/env bash
# Nightly logical backup of the production databases with retention.
#
# Dumps production_db plus metabase_app (Metabase's own application database).
# A database that does not exist is skipped, so the same script works before
# and after Metabase is deployed.
#
# Install:
#   sudo cp backup_production_db.sh /usr/local/bin/
#   sudo chmod +x /usr/local/bin/backup_production_db.sh
# Cron (root):
#   59 23 * * * /usr/local/bin/backup_production_db.sh >> /var/log/pg_backup.log 2>&1
# Run it as root (it sudo's to postgres internally) or as postgres directly.
set -euo pipefail

BACKUP_DIR="/var/backups/postgresql/production_db"
KEEP_DAYS=14
DATABASES="${DATABASES:-production_db metabase_app}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%F_%H%M)"

# works whether invoked as root (sudo -> postgres) or already as postgres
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

  # retention: drop dumps older than KEEP_DAYS
  find "$BACKUP_DIR" -name "${DB}_*.dump" -type f -mtime +"$KEEP_DAYS" -delete

  echo "[$(date -Is)] backup ok: $OUT ($(du -h "$OUT" | cut -f1))"
done
