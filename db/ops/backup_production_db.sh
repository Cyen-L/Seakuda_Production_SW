#!/usr/bin/env bash
# Nightly logical backup of production_db with retention.
#
# Install:
#   sudo cp backup_production_db.sh /usr/local/bin/
#   sudo chmod +x /usr/local/bin/backup_production_db.sh
# Cron (root):
#   17 2 * * * /usr/local/bin/backup_production_db.sh >> /var/log/pg_backup.log 2>&1
# Run it as root (it sudo's to postgres internally) or as postgres directly.
set -euo pipefail

BACKUP_DIR="/var/backups/postgresql/production_db"
KEEP_DAYS=14
DB="production_db"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%F_%H%M)"
OUT="$BACKUP_DIR/${DB}_${STAMP}.dump"

# works whether invoked as root (sudo -> postgres) or already as postgres
if [ "$(id -un)" = "postgres" ]; then
  pg_dump -Fc -d "$DB" -f "$OUT"
else
  sudo -u postgres pg_dump -Fc -d "$DB" -f "$OUT"
fi

# retention: drop dumps older than KEEP_DAYS
find "$BACKUP_DIR" -name "${DB}_*.dump" -type f -mtime +"$KEEP_DAYS" -delete

echo "[$(date -Is)] backup ok: $OUT ($(du -h "$OUT" | cut -f1))"
