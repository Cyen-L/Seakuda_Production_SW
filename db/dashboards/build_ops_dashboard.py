"""Generate the Grafana "production_db - Ops" dashboard JSON, panel by panel.

The dashboard watches the production server itself: backup freshness, disk and
database health, how much each station writes and queries, and whether the hosts
on the line answer ping. Panel definitions (positions, SQL and thresholds) live
here in Python; running this script rewrites db/dashboards/grafana_ops_dashboard.json,
which is then imported into Grafana. The SQL runs against production_db and reads
the ops_* tables that the server-side collectors fill.

Usage (from the repository root):

    python db/dashboards/build_ops_dashboard.py
"""
import json
import os

# Grafana's datasource placeholder; the uid is remapped on import to the real one.
DS = {"type": "postgres", "uid": "prod-db"}
OUT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "db", "dashboards", "grafana_ops_dashboard.json",
)


def steps(*items):
    """Grafana threshold steps from (color, value) pairs; None means the lower bound."""
    return [{"color": c, "value": v} for c, v in items]


def stat(pid, title, sql, x, y, w, h, unit="short", threshold=None, desc=""):
    """A single-value stat panel coloured by thresholds, at grid position (x, y)."""
    return {
        "id": pid,
        "type": "stat",
        "title": title,
        "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "datasource": DS,
        "targets": [{"refId": "A", "format": "table", "rawSql": sql}],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": threshold or steps(("green", None))},
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "background",
            "graphMode": "none",
            "textMode": "auto",
        },
    }


def gauge(pid, title, sql, x, y, w, h, threshold=None, desc=""):
    """A 0-100 percent gauge panel coloured by thresholds, at grid position (x, y)."""
    return {
        "id": pid,
        "type": "gauge",
        "title": title,
        "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "datasource": DS,
        "targets": [{"refId": "A", "format": "table", "rawSql": sql}],
        "fieldConfig": {
            "defaults": {
                "unit": "percent",
                "min": 0,
                "max": 100,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": threshold or steps(("green", None))},
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": False,
            "showThresholdMarkers": True,
            "sizing": "auto",
            "minVizWidth": 75,
            "minVizHeight": 75,
            "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom"},
            "displayMode": "gradient",
            "orientation": "auto",
        },
    }


def table(pid, title, sql, x, y, w, h, desc=""):
    """A plain table panel showing the query's rows, at grid position (x, y)."""
    return {
        "id": pid,
        "type": "table",
        "title": title,
        "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "datasource": DS,
        "targets": [{"refId": "A", "format": "table", "rawSql": sql}],
        "fieldConfig": {"defaults": {}, "overrides": []},
        "options": {"showHeader": True, "sortBy": []},
    }


def timeseries(pid, title, sql, x, y, w, h, draw="line", fill=10, desc=""):
    """A time-series panel (line or bar, with fill opacity) at grid position (x, y)."""
    return {
        "id": pid,
        "type": "timeseries",
        "title": title,
        "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "datasource": DS,
        "targets": [{"refId": "A", "format": "time_series", "rawSql": sql}],
        "fieldConfig": {
            "defaults": {
                "unit": "short",
                "custom": {
                    "drawStyle": draw,
                    "lineWidth": 2,
                    "fillOpacity": fill,
                    "showPoints": "never",
                },
            },
            "overrides": [],
        },
        "options": {
            "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull"]},
            "tooltip": {"mode": "multi", "sort": "none"},
        },
    }


def row(pid, title, y):
    """A full-width collapsible section header row at vertical position y."""
    return {
        "id": pid,
        "type": "row",
        "title": title,
        "collapsed": False,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
        "panels": [],
    }


# Records written per hour, one series per station. BC has no result table of its own:
# a finished product is registered as an item, so BC's writes are the product items
# created in that window (model.kind = 'product').
WRITES = """
WITH w AS (
  SELECT 'BS' AS station, produced_time AS ts FROM bs_result
  UNION ALL SELECT 'PC', produced_time FROM pc_result
  UNION ALL SELECT 'WD', produced_time FROM wd_result
  UNION ALL SELECT 'FT', produced_time FROM ft_result
  UNION ALL SELECT 'HP', produced_time FROM hp_result
  UNION ALL SELECT 'BC', i.registered_at
    FROM item i JOIN model m ON m.id = i.model_id
   WHERE m.kind = 'product'
)
SELECT date_trunc('hour', ts) AS time,
       count(*) FILTER (WHERE station='BS') AS bs,
       count(*) FILTER (WHERE station='PC') AS pc,
       count(*) FILTER (WHERE station='WD') AS wd,
       count(*) FILTER (WHERE station='BC') AS bc,
       count(*) FILTER (WHERE station='FT') AS ft,
       count(*) FILTER (WHERE station='HP') AS hp
FROM w
WHERE $__timeFilter(ts)
GROUP BY 1
ORDER BY 1
"""

# ops_query_calls holds a cumulative calls_read per station role from pg_stat_statements.
# The LAG window turns that into the calls made between snapshots, so summing them per
# hour gives an approximate read rate (never below 0 after a stats reset).
CALLS = """
WITH x AS (
  SELECT ts, station_id, calls_read,
         lag(calls_read) OVER (PARTITION BY station_id ORDER BY ts) AS prev
  FROM ops_query_calls
  WHERE $__timeFilter(ts)
),
d AS (
  SELECT ts, station_id,
         GREATEST(calls_read - coalesce(prev, calls_read), 0) AS reads
  FROM x
)
SELECT date_trunc('hour', ts) AS time,
       sum(reads) FILTER (WHERE station_id='BS') AS bs,
       sum(reads) FILTER (WHERE station_id='PC') AS pc,
       sum(reads) FILTER (WHERE station_id='WD') AS wd,
       sum(reads) FILTER (WHERE station_id='BC') AS bc,
       sum(reads) FILTER (WHERE station_id='FT') AS ft,
       sum(reads) FILTER (WHERE station_id='HP') AS hp
FROM d
GROUP BY 1
ORDER BY 1
"""

# Last-24h view of the same write counts, one row per station including zeroes, plus
# how long ago each station last wrote (so a stopped station shows up).
WRITES_TABLE = """
WITH s(station) AS (VALUES ('BS'),('PC'),('WD'),('BC'),('FT'),('HP')),
w AS (
  SELECT 'BS' AS station, produced_time AS ts FROM bs_result
  UNION ALL SELECT 'PC', produced_time FROM pc_result
  UNION ALL SELECT 'WD', produced_time FROM wd_result
  UNION ALL SELECT 'FT', produced_time FROM ft_result
  UNION ALL SELECT 'HP', produced_time FROM hp_result
  UNION ALL SELECT 'BC', i.registered_at
    FROM item i JOIN model m ON m.id = i.model_id
   WHERE m.kind = 'product'
)
SELECT s.station,
       count(w.ts) AS writes_24h,
       max(w.ts) AS last_write,
       round(extract(epoch FROM (now() - max(w.ts))) / 60) AS minutes_since
FROM s
LEFT JOIN w ON w.station = s.station AND w.ts >= now() - interval '24 hours'
GROUP BY s.station
ORDER BY s.station
"""

# Last-24h view of the query-call proxy, one row per station role.
CALLS_TABLE = """
WITH s(station_id) AS (VALUES ('BS'),('PC'),('WD'),('BC'),('FT'),('HP')),
x AS (
  SELECT ts, station_id, calls_read,
         lag(calls_read) OVER (PARTITION BY station_id ORDER BY ts) AS prev
  FROM ops_query_calls
  WHERE ts >= now() - interval '24 hours'
),
d AS (
  SELECT ts, station_id,
         GREATEST(calls_read - coalesce(prev, calls_read), 0) AS reads
  FROM x
),
agg AS (
  SELECT station_id, sum(reads) AS reads_24h, max(ts) AS last_snapshot
  FROM d GROUP BY station_id
)
SELECT s.station_id AS station,
       coalesce(a.reads_24h, 0) AS query_calls_24h,
       a.last_snapshot
FROM s
LEFT JOIN agg a ON a.station_id = s.station_id
ORDER BY s.station_id
"""

# Panel layout is a 24-column grid; each panel's x/y/w/h places it directly, so moving
# a panel means changing its coordinates here and regenerating the JSON.
panels = [
    stat(
        1, "Latest dump age",
        "SELECT dump_age_h AS value FROM ops_backup_health WHERE dump_age_h IS NOT NULL ORDER BY ts DESC LIMIT 1",
        0, 0, 4, 4, "h",
        steps(("green", None), ("orange", 20), ("red", 26)),
        "Hours since the newest logical dump. Green < 20h, red >= 26h.",
    ),
    stat(
        2, "Base backup age",
        "SELECT base_age_d AS value FROM ops_backup_health WHERE base_age_d IS NOT NULL ORDER BY ts DESC LIMIT 1",
        4, 0, 4, 4, "d",
        steps(("green", None), ("orange", 6), ("red", 8)),
        "Days since the newest pg_basebackup. Green < 6d, red >= 8d.",
    ),
    stat(
        3, "Pending WAL",
        "SELECT pending_wal AS value FROM ops_backup_health WHERE pending_wal IS NOT NULL ORDER BY ts DESC LIMIT 1",
        8, 0, 4, 4, "short",
        steps(("green", None), ("orange", 1), ("red", 5)),
        "WAL segments waiting in pg_wal/archive_status (*.ready). Green 0, red >= 5.",
    ),
    table(
        4, "Last restore drill",
        "SELECT restore_result AS result, ts AS checked_at, round(extract(epoch FROM (now() - ts)) / 86400.0, 1) AS age_days FROM ops_backup_health WHERE restore_result IS NOT NULL ORDER BY ts DESC LIMIT 1",
        12, 0, 6, 4,
        "Latest PASS/FAIL from restore_drill.sh.",
    ),
    gauge(
        5, "Disk free (fuel gauge)",
        "SELECT COALESCE((SELECT disk_free_pct FROM ops_os_metrics ORDER BY ts DESC LIMIT 1), (SELECT disk_free_pct FROM ops_backup_health WHERE disk_free_pct IS NOT NULL ORDER BY ts DESC LIMIT 1)) AS value",
        18, 0, 6, 4,
        steps(("red", None), ("orange", 10), ("green", 20)),
        "Root filesystem free %. Green >= 20%, red < 10%.",
    ),
    timeseries(
        6, "Station writes / hour",
        WRITES, 0, 4, 12, 8, draw="bars", fill=60,
        desc="Records written per hour by each station (BC = finished products registered).",
    ),
    timeseries(
        7, "Station query calls / hour (proxy)",
        CALLS, 12, 4, 12, 8, draw="line", fill=10,
        desc="Cumulative pg_stat_statements calls per station role, differenced per snapshot. Proxy for reads.",
    ),
    table(
        8, "Station writes (24h)",
        WRITES_TABLE, 0, 12, 12, 9,
        "Writes in the last 24 hours and the last write per station.",
    ),
    table(
        9, "Station query calls (24h, proxy)",
        CALLS_TABLE, 12, 12, 12, 9,
        "SELECT/WITH calls in the last 24 hours per station role. Proxy, not row counts.",
    ),
    row(10, "DB health", 21),
    stat(
        11, "Connections",
        "SELECT count(*) AS value FROM pg_stat_activity",
        0, 22, 6, 4, "short",
        steps(("green", None), ("orange", 20), ("red", 28)),
    ),
    stat(
        12, "Cache hit %",
        "SELECT round(100.0 * blks_hit / NULLIF(blks_hit + blks_read, 0), 2) AS value FROM pg_stat_database WHERE datname = current_database()",
        6, 22, 6, 4, "percent",
        steps(("red", None), ("orange", 95), ("green", 99)),
    ),
    stat(
        13, "Long tx / lock waits",
        "SELECT (SELECT count(*) FROM pg_stat_activity WHERE state <> 'idle' AND now() - xact_start > interval '5 minutes') AS long_tx, (SELECT count(*) FROM pg_locks WHERE NOT granted) AS lock_waits",
        12, 22, 6, 4, "short",
        steps(("green", None), ("orange", 1), ("red", 5)),
    ),
    stat(
        14, "Active sessions",
        "SELECT count(*) AS value FROM pg_stat_activity WHERE state = 'active'",
        18, 22, 6, 4, "short",
    ),
    table(
        15, "Table sizes",
        "SELECT relname AS table_name, pg_size_pretty(pg_total_relation_size(oid)) AS size FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' ORDER BY pg_total_relation_size(oid) DESC",
        12, 26, 12, 8,
    ),
    table(
        16, "Slow queries (pg_stat_statements)",
        "SELECT left(query, 100) AS query, calls, round(mean_exec_time::numeric, 2) AS mean_ms, round(total_exec_time::numeric) AS total_ms FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20",
        0, 26, 12, 8,
    ),
    timeseries(
        17, "Row growth (ops_metrics)",
        "SELECT ts AS time, bs_rows AS bs_result, wd_detail_rows AS wd_detail, ft_rows AS ft_result FROM ops_metrics WHERE $__timeFilter(ts) ORDER BY ts",
        0, 34, 24, 8, draw="line", fill=10,
        desc="Row counts sampled every 5 minutes.",
    ),
    row(18, "Hosts online", 42),
    stat(
        19, "Probe age",
        "SELECT round(extract(epoch FROM (now() - max(checked_at)))) AS value FROM ops_host_state",
        0, 43, 4, 4, "s",
        steps(("green", None), ("orange", 180), ("red", 600)),
        "Seconds since the probe last wrote a row. Red means the collector stopped, not that the hosts are down.",
    ),
    table(
        20, "Hosts",
        "SELECT host(ip) AS ip, CASE WHEN ping_ok THEN 'up' ELSE 'DOWN' END AS state, rtt_ms, round(extract(epoch FROM (now() - checked_at))) AS age_s FROM ops_host_state ORDER BY ip",
        4, 43, 20, 9,
        "One row per address: .2 database server, .101 BS, .102 PC, .103 WD, .104 BC, .251 core switch, .252-.254 access switches. ICMP only: up means the host answers ping, not that its app is running. When .2 itself is down nothing can be written, so every row simply stops ageing.",
    ),
]

# Fixed uid so re-importing replaces the same dashboard instead of creating a copy.
dashboard = {
    "annotations": {"list": []},
    "editable": True,
    "graphTooltip": 0,
    "links": [],
    "panels": panels,
    "refresh": "1m",
    "schemaVersion": 39,
    "tags": ["production_db", "ops", "recovery"],
    "templating": {"list": []},
    "time": {"from": "now-7d", "to": "now"},
    "timepicker": {},
    "timezone": "browser",
    "title": "production_db - Ops",
    "uid": "prod-db-ops",
    "version": 2,
    "weekStart": "",
}

# db/dashboards/ already exists in the repo; create it anyway for a fresh checkout.
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(dashboard, f, indent=2, ensure_ascii=False)
    f.write("\n")

print("wrote", OUT, "panels", len(panels))
