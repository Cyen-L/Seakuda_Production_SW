#!/usr/bin/env bash
# check_backup_health.sh - verify the production_db backup chain.
#
# Checks: newest logical dump (age/size/integrity), dump retention count,
#         newest base backup, WAL archive progress and size, pg_stat_archiver
#         failures, archive_mode, and free space on the backup filesystem.
#
# Install:
#   sudo install -m 0755 check_backup_health.sh /usr/local/bin/
#
# Cron (root):
#   20 * * * * /usr/local/bin/check_backup_health.sh >> /var/log/pg_backup_health.log 2>&1
#
# Exit codes: 0 = ok, 1 = warning, 2 = critical.
# Warnings/criticals also go to syslog (tag: pg_backup_health).
set -uo pipefail

export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

DB="${DB:-production_db}"
EXTRA_DBS="${EXTRA_DBS:-metabase_app}"
DUMP_DIR="${DUMP_DIR:-/var/backups/postgresql/production_db}"
BASE_DIR="${BASE_DIR:-/var/backups/postgresql/base}"
WAL_DIR="${WAL_DIR:-/var/backups/postgresql/wal}"
STATE_FILE="${STATE_FILE:-/var/lib/pg_backup_health.state}"

MAX_DUMP_AGE_H="${MAX_DUMP_AGE_H:-26}"
MAX_BASE_AGE_D="${MAX_BASE_AGE_D:-8}"
MIN_DUMPS="${MIN_DUMPS:-7}"
MIN_DUMP_KB="${MIN_DUMP_KB:-100}"
MIN_FREE_PCT="${MIN_FREE_PCT:-10}"
MIN_FREE_WARN_PCT="${MIN_FREE_WARN_PCT:-20}"
MAX_WAL_GB="${MAX_WAL_GB:-40}"
WAL_IDLE_WARN_H="${WAL_IDLE_WARN_H:-48}"

WARNINGS=0
CRITICALS=0

log()  { printf '%s [%s] %s\n' "$(date -Is)" "$1" "$2"; }
ok()   { log OK   "$1"; }
warn() { log WARN "$1"; WARNINGS=$((WARNINGS + 1)); logger -t pg_backup_health -p user.warning "$1" 2>/dev/null || true; }
crit() { log CRIT "$1"; CRITICALS=$((CRITICALS + 1)); logger -t pg_backup_health -p user.err "$1" 2>/dev/null || true; }

if [ "$(id -u)" -ne 0 ] && [ "$(id -un)" != "postgres" ]; then
  echo "run as root or postgres (cron does this)" >&2
  exit 2
fi

as_postgres() {
  if [ "$(id -un)" = "postgres" ]; then "$@"; else sudo -n -u postgres "$@"; fi
}

psql_val() {
  as_postgres psql -X -A -t -d "$DB" -c "$1" 2>/dev/null
}

psql_exec() {
  as_postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "$1" >/dev/null
}

# --- 1. newest logical dump -------------------------------------------------
latest_dump=$(find "$DUMP_DIR" -maxdepth 1 -type f -name "${DB}_*.dump" \
  -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)

if [ -z "$latest_dump" ]; then
  crit "no logical dump found in $DUMP_DIR"
else
  age_h=$(( ( $(date +%s) - $(stat -c %Y "$latest_dump") ) / 3600 ))
  size_kb=$(( $(stat -c %s "$latest_dump") / 1024 ))

  if [ "$age_h" -gt "$MAX_DUMP_AGE_H" ]; then
    crit "newest dump is ${age_h}h old (limit ${MAX_DUMP_AGE_H}h): $latest_dump"
  elif [ "$age_h" -gt $((MAX_DUMP_AGE_H - 6)) ]; then
    warn "newest dump is ${age_h}h old: $latest_dump"
  else
    ok "newest dump is ${age_h}h old: $(basename "$latest_dump")"
  fi

  if [ "$size_kb" -lt "$MIN_DUMP_KB" ]; then
    crit "newest dump is only ${size_kb}KB (limit ${MIN_DUMP_KB}KB)"
  else
    ok "dump size ${size_kb}KB"
  fi

  if as_postgres pg_restore -l "$latest_dump" >/dev/null 2>&1; then
    ok "dump archive is readable (pg_restore -l)"
  else
    crit "pg_restore cannot read $latest_dump"
  fi
fi

# --- 2. retention ------------------------------------------------------------
dump_count=$(find "$DUMP_DIR" -maxdepth 1 -type f -name "${DB}_*.dump" 2>/dev/null | wc -l)
if [ "$dump_count" -lt "$MIN_DUMPS" ]; then
  warn "only ${dump_count} dumps kept (expected at least ${MIN_DUMPS})"
else
  ok "${dump_count} dumps kept"
fi

# --- 2b. auxiliary database dumps (Metabase's app DB) ------------------------
for extra_db in $EXTRA_DBS; do
  exists=$(psql_val "SELECT 1 FROM pg_database WHERE datname = '$extra_db'")
  [ "$exists" = "1" ] || continue

  latest_extra=$(find "$DUMP_DIR" -maxdepth 1 -type f -name "${extra_db}_*.dump" \
    -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)
  if [ -z "$latest_extra" ]; then
    crit "no dump found for $extra_db in $DUMP_DIR"
    continue
  fi

  extra_age_h=$(( ( $(date +%s) - $(stat -c %Y "$latest_extra") ) / 3600 ))
  extra_size_kb=$(( $(stat -c %s "$latest_extra") / 1024 ))
  if [ "$extra_age_h" -gt "$MAX_DUMP_AGE_H" ]; then
    crit "$extra_db dump is ${extra_age_h}h old (limit ${MAX_DUMP_AGE_H}h)"
  elif [ "$extra_size_kb" -lt "$MIN_DUMP_KB" ]; then
    crit "$extra_db dump is only ${extra_size_kb}KB"
  else
    ok "$extra_db dump is ${extra_age_h}h old (${extra_size_kb}KB)"
  fi
done

# --- 3. weekly base backup ---------------------------------------------------
# pg_basebackup writes backup_manifest last, so a run that died halfway leaves a
# dated directory that is not a usable backup. Skip those when picking the newest
# one, and report the newest incomplete directory separately.
latest_base=""
incomplete_base=""
for d in $(find "$BASE_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null | sort -r); do
  if [ -f "$BASE_DIR/$d/backup_manifest" ]; then
    latest_base="$d"
    break
  fi
  [ -n "$incomplete_base" ] || incomplete_base="$d"
done

if [ -n "$incomplete_base" ]; then
  crit "base backup $incomplete_base has no backup_manifest (incomplete)"
fi

if [ -z "$latest_base" ]; then
  crit "no base backup in $BASE_DIR"
else
  base_epoch=$(date -d "$latest_base" +%s 2>/dev/null || echo 0)
  if [ "$base_epoch" -eq 0 ]; then
    warn "base backup directory is not dated: $latest_base"
  else
    base_age_d=$(( ( $(date +%s) - base_epoch ) / 86400 ))
    if [ "$base_age_d" -gt "$MAX_BASE_AGE_D" ]; then
      crit "newest base backup is ${base_age_d}d old (limit ${MAX_BASE_AGE_D}d): $latest_base"
    else
      ok "newest base backup is ${base_age_d}d old: $latest_base"
    fi
  fi
fi

# --- 4. WAL archiving --------------------------------------------------------
mode=$(psql_val "SHOW archive_mode")
if [ "$mode" = "on" ]; then
  ok "archive_mode = on"
else
  crit "archive_mode = '${mode:-unknown}' (expected on)"
fi

wal_count=$(find "$WAL_DIR" -maxdepth 1 -type f 2>/dev/null | wc -l)
data_dir=$(psql_val "SHOW data_directory")
pending_wal=""
if [ -n "$data_dir" ] && [ -d "$data_dir/pg_wal/archive_status" ]; then
  pending_wal=$(find "$data_dir/pg_wal/archive_status" -maxdepth 1 -type f -name '*.ready' 2>/dev/null | wc -l)
fi
newest_wal_epoch=$(find "$WAL_DIR" -maxdepth 1 -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1 | cut -d. -f1)
if [ "$wal_count" -eq 0 ]; then
  crit "no WAL segments in $WAL_DIR"
elif [ -n "$newest_wal_epoch" ]; then
  wal_age_h=$(( ( $(date +%s) - newest_wal_epoch ) / 3600 ))
  if [ "$wal_age_h" -gt "$WAL_IDLE_WARN_H" ]; then
    warn "no WAL archived for ${wal_age_h}h (database may be idle)"
  else
    ok "${wal_count} WAL segments, newest ${wal_age_h}h old"
  fi
fi

wal_bytes=$(du -sb "$WAL_DIR" 2>/dev/null | cut -f1)
if [ -n "${wal_bytes:-}" ]; then
  wal_gb=$(( wal_bytes / 1073741824 ))
  if [ "$wal_gb" -ge "$MAX_WAL_GB" ]; then
    warn "WAL archive is ${wal_gb}GB (limit ${MAX_WAL_GB}GB) - is prune_wal_archive.sh running?"
  else
    ok "WAL archive is ${wal_gb}GB"
  fi
fi

arch_line=$(psql_val "SELECT archived_count || '|' || failed_count || '|' || coalesce(last_archived_time::text, '') || '|' || coalesce(last_failed_time::text, '') FROM pg_stat_archiver")
if [ -z "$arch_line" ]; then
  crit "cannot read pg_stat_archiver"
else
  IFS='|' read -r archived failed last_arch last_fail <<< "$arch_line"
  prev_failed=0
  if [ -f "$STATE_FILE" ]; then
    prev_failed=$(awk 'NR==1 && $1 ~ /^[0-9]+$/ {print $1}' "$STATE_FILE")
    prev_failed=${prev_failed:-0}
  fi

  if [ "${failed:-0}" -gt "$prev_failed" ]; then
    crit "pg_stat_archiver.failed_count grew ${prev_failed} -> ${failed}"
  else
    ok "archiver: archived=${archived} failed=${failed}"
  fi

  if [ -n "$last_fail" ] && [ -n "$last_arch" ] && [[ "$last_fail" > "$last_arch" ]]; then
    warn "last archiver failure (${last_fail}) is newer than last success (${last_arch})"
  fi

  if [ "$(id -u)" -eq 0 ] || [ "$(id -un)" = "postgres" ]; then
    printf '%s %s %s\n' "${failed:-0}" "${archived:-0}" "$(date -Is)" > "$STATE_FILE" 2>/dev/null \
      || warn "cannot write state file $STATE_FILE"
  fi
fi

# --- 5. disk space -----------------------------------------------------------
use_pct=$(df -P "$DUMP_DIR" 2>/dev/null | awk 'NR==2 {gsub("%", "", $5); print $5}')
if [ -n "$use_pct" ]; then
  free_pct=$((100 - use_pct))
  if [ "$free_pct" -le "$MIN_FREE_PCT" ]; then
    crit "backup filesystem only ${free_pct}% free (limit ${MIN_FREE_PCT}%)"
  elif [ "$free_pct" -le "$MIN_FREE_WARN_PCT" ]; then
    warn "backup filesystem only ${free_pct}% free (warn below ${MIN_FREE_WARN_PCT}%)"
  else
    ok "backup filesystem ${free_pct}% free"
  fi
fi

# --- persist the latest numbers for Grafana ----------------------------------
dump_sql=${age_h:-NULL}
base_sql=${base_age_d:-NULL}
pending_sql=${pending_wal:-NULL}
disk_sql=NULL
if [ -n "${use_pct:-}" ]; then
  disk_sql=$((100 - use_pct))
fi
psql_exec "INSERT INTO public.ops_backup_health
             (dump_age_h, base_age_d, pending_wal, disk_free_pct)
           VALUES ($dump_sql, $base_sql, $pending_sql, $disk_sql);
           DELETE FROM public.ops_backup_health
            WHERE ts < now() - interval '180 days';" \
  || warn "cannot write ops_backup_health"

# --- verdict -----------------------------------------------------------------
if [ "$CRITICALS" -gt 0 ]; then
  log SUMMARY "${CRITICALS} critical, ${WARNINGS} warning"
  exit 2
elif [ "$WARNINGS" -gt 0 ]; then
  log SUMMARY "${WARNINGS} warning"
  exit 1
fi
log SUMMARY "all checks passed"
exit 0
