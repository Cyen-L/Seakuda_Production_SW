#!/usr/bin/env bash
# collect_station_health.sh - one row per station machine per minute.
# Run as root via cron:
#   * * * * * /usr/local/bin/collect_station_health.sh >> /var/log/ops_station_health.log 2>&1
set -euo pipefail

DB="production_db"
KEEP_DAYS=1

# "<station_id>:<ip>" - one line per MACHINE. FT and HP each run on more than
# one PC, so a station_id may legitimately appear more than once.
STATIONS="
bs:192.168.100.101
pc:192.168.100.102
wd:192.168.100.103
bc:192.168.100.104
"

values=""
for entry in $STATIONS; do
    station=${entry%%:*}
    ip=${entry#*:}

    # ICMP is the only thing the stations answer: every inbound TCP port and
    # NetBIOS 137 are dropped, so one ping is the whole liveness check.
    rtt=$(ping -n -c 1 -W 1 "$ip" 2>/dev/null \
          | awk -F'time=' '/time=/ {split($2, a, " "); printf "%.0f", a[1]}') || true

    if [ -n "${rtt:-}" ]; then
        ok=true
    else
        ok=false
        rtt=NULL
    fi

    values+="('$station', '$ip', $ok, $rtt, now()),"
done
values=${values%,}

sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "
INSERT INTO public.ops_station_state (station_id, ip, ping_ok, rtt_ms, checked_at)
VALUES $values
ON CONFLICT (station_id, ip) DO UPDATE
   SET ping_ok    = excluded.ping_ok,
       rtt_ms     = excluded.rtt_ms,
       checked_at = excluded.checked_at;

DELETE FROM public.ops_station_state
 WHERE checked_at < now() - interval '$KEEP_DAYS day';
"
