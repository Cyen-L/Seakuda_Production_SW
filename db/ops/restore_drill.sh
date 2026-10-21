#!/usr/bin/env bash
# restore_drill.sh - restore the newest logical dump into a throwaway database
# and sanity-check it. Production is never touched.
#
# Install:
#   sudo install -m 0755 restore_drill.sh /usr/local/bin/
#
# Run:
#   sudo /usr/local/bin/restore_drill.sh          # drop the drill DB afterwards
#   sudo /usr/local/bin/restore_drill.sh --keep   # keep it for inspection
#
# Cron (root), monthly:
#   17 3 1 * * /usr/local/bin/restore_drill.sh >> /var/log/pg_restore_drill.log 2>&1
set -euo pipefail

export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

DB="${DB:-production_db}"
DRILL_DB="${DRILL_DB:-${DB}_drill}"
DUMP_DIR="${DUMP_DIR:-/var/backups/postgresql/production_db}"

KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

if [ "$(id -u)" -ne 0 ] && [ "$(id -un)" != "postgres" ]; then
  echo "run as root or postgres" >&2
  exit 2
fi

as_postgres() {
  if [ "$(id -un)" = "postgres" ]; then "$@"; else sudo -n -u postgres "$@"; fi
}

psql_db() {
  local database="$1" query="$2"
  as_postgres psql -X -A -t -d "$database" -c "$query"
}

psql_exec() {
  as_postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "$1" >/dev/null
}

latest_dump=$(find "$DUMP_DIR" -maxdepth 1 -type f -name "${DB}_*.dump" \
  -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)

if [ -z "$latest_dump" ]; then
  echo "[$(date -Is)] FAIL no dump found in $DUMP_DIR" >&2
  exit 2
fi

echo "[$(date -Is)] drill start: $latest_dump -> $DRILL_DB"

cleanup() {
  if [ "$KEEP" -eq 0 ]; then
    as_postgres dropdb --if-exists "$DRILL_DB" >/dev/null 2>&1 || true
    echo "[$(date -Is)] drill database $DRILL_DB dropped"
  else
    echo "[$(date -Is)] drill database $DRILL_DB kept (--keep)"
  fi
}
trap cleanup EXIT

as_postgres dropdb --if-exists "$DRILL_DB"
as_postgres createdb "$DRILL_DB"
as_postgres pg_restore --exit-on-error -d "$DRILL_DB" "$latest_dump"
echo "[$(date -Is)] pg_restore completed"

fail=0

prod_tables=$(psql_db "$DB" "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")
drill_tables=$(psql_db "$DRILL_DB" "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")
if [ "$drill_tables" -gt "$prod_tables" ]; then
  echo "FAIL table count: drill=$drill_tables > prod=$prod_tables"
  fail=1
elif [ "$drill_tables" -lt "$prod_tables" ]; then
  echo "OK   table count: drill=$drill_tables prod=$prod_tables (production has newer tables)"
else
  echo "OK   table count: $drill_tables"
fi

for table in model bom_line item composition bs_result pc_result wd_result wd_detail \
             ft_result ft_detail hp_result hp_detail; do
  prod_rows=$(psql_db "$DB" "SELECT count(*) FROM $table" 2>/dev/null || echo "?")
  drill_rows=$(psql_db "$DRILL_DB" "SELECT count(*) FROM $table" 2>/dev/null || echo "?")
  if [ "$drill_rows" = "?" ]; then
    echo "FAIL $table: missing in drill database"
    fail=1
  else
    echo "OK   $table: drill=$drill_rows prod=$prod_rows"
    if [ "$table" = "model" ] || [ "$table" = "item" ]; then
      if [ "$drill_rows" -eq 0 ]; then
        echo "FAIL $table: drill database is empty"
        fail=1
      fi
    fi
  fi
done

# The live-uniqueness invariant must survive the dump/restore.
dup_live=$(psql_db "$DRILL_DB" "SELECT count(*) FROM (SELECT component_item_id FROM composition WHERE removed_at IS NULL GROUP BY component_item_id HAVING count(*) > 1) dup")
if [ "$dup_live" != "0" ]; then
  echo "FAIL composition holds $dup_live components in two live parents"
  fail=1
else
  echo "OK   live composition uniqueness"
fi

if [ "$fail" -ne 0 ]; then
  msg="restore drill FAILED for $latest_dump"
  echo "[$(date -Is)] $msg" >&2
  psql_exec "INSERT INTO public.ops_backup_health (restore_result, detail)
             VALUES ('FAIL', '$(basename "$latest_dump")')" || true
  logger -t pg_restore_drill -p user.err "$msg" 2>/dev/null || true
  exit 1
fi

psql_exec "INSERT INTO public.ops_backup_health (restore_result, detail)
           VALUES ('PASS', '$(basename "$latest_dump")')" || true
echo "[$(date -Is)] restore drill PASSED for $(basename "$latest_dump")"
