#!/usr/bin/env bash
# sync_backup_offsite.sh - mirror the backup tree to another machine or NAS.
#
# Not installed on seakuda-production-server yet: there is no offsite device
# on the production network (2026-10-19). Fill in DEST and install it once a
# NAS or spare machine exists.
#
# Install:
#   sudo install -m 0755 sync_backup_offsite.sh /usr/local/bin/
#   sudo install -d -o postgres -g postgres -m 0700 /var/lib/pg_backup_offsite
#   sudo -u postgres ssh-keygen -t ed25519 -N '' -f /var/lib/pg_backup_offsite/id_ed25519
#   # put the public key in DEST's authorized_keys, then test:
#   sudo -u postgres /usr/local/bin/sync_backup_offsite.sh
#
# Cron (root), after the nightly dump:
#   35 0 * * * /usr/local/bin/sync_backup_offsite.sh >> /var/log/pg_backup_offsite.log 2>&1
#
# DEST examples:
#   DEST="backup@192.168.100.50:/volume1/seakuda"
#   DEST="backup@nas.local:/backups/seakuda"
set -euo pipefail

export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

DB="${DB:-production_db}"
ROOT_DIR="${ROOT_DIR:-/var/backups/postgresql}"
DEST="${DEST:-}"
SSH_KEY="${SSH_KEY:-/var/lib/pg_backup_offsite/id_ed25519}"
MIN_DUMPS="${MIN_DUMPS:-7}"

if [ -z "$DEST" ]; then
  echo "DEST is not set. Example: DEST=backup@nas.local:/backups/seakuda" >&2
  exit 2
fi

if [ "$(id -u)" -ne 0 ] && [ "$(id -un)" != "postgres" ]; then
  echo "run as root or postgres" >&2
  exit 2
fi

# Refuse to mirror an empty or broken dump directory: rsync --delete would
# otherwise wipe the offsite copy as well.
dump_count=$(find "$ROOT_DIR/$DB" -maxdepth 1 -type f -name "${DB}_*.dump" 2>/dev/null | wc -l)
if [ "$dump_count" -lt "$MIN_DUMPS" ]; then
  echo "only $dump_count dumps locally; refusing to mirror (minimum $MIN_DUMPS)" >&2
  exit 2
fi

SSH_CMD="ssh -i $SSH_KEY -o BatchMode=yes -o StrictHostKeyChecking=accept-new"

echo "[$(date -Is)] mirroring $ROOT_DIR to $DEST"
rsync -a --delete --partial -e "$SSH_CMD" "$ROOT_DIR/$DB/" "$DEST/dumps/"
rsync -a --delete --partial -e "$SSH_CMD" "$ROOT_DIR/base/" "$DEST/base/"
rsync -a --delete --partial -e "$SSH_CMD" "$ROOT_DIR/wal/" "$DEST/wal/"
echo "[$(date -Is)] offsite mirror ok"

# Verify the newest local dump is present on the destination.
newest=$(basename "$(find "$ROOT_DIR/$DB" -maxdepth 1 -type f -name "${DB}_*.dump" -printf '%T@ %p\n' | sort -n | tail -1 | cut -d' ' -f2-)")
if rsync -a --dry-run --itemize-changes -e "$SSH_CMD" "$ROOT_DIR/$DB/$newest" "$DEST/dumps/" | grep -q '^>'; then
  echo "newest dump did not arrive at $DEST" >&2
  logger -t pg_backup_offsite -p user.err "newest dump $newest missing at $DEST" 2>/dev/null || true
  exit 1
fi
echo "[$(date -Is)] verified $newest at $DEST"
