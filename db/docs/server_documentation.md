# Seakuda Production Server — System Documentation

**Version:** 1.1
**Last updated:** 2026-12-16
**Scope:** Central database server, station data flow, database design, backup/recovery, monitoring, security, system assessment, access/account handover.

This document describes how the Seakuda production server works and summarizes the current system's strengths and limitations. It consolidates information from `README_ENG.md`, `db/docs/ENGINEER_GUIDE.txt`, `db/docs/ops_setup.md`, `db/docs/production_flow.md`, `db/docs/revision_policy.md`, and `db/sql/schema.sql`.

## Contents

1. [System Overview](#1-system-overview)
2. [Services & Tools](#2-services--tools)
3. [Database Design](#3-database-design)
4. [Backup & Recovery](#4-backup--recovery)
5. [Monitoring & Operations](#5-monitoring--operations)
6. [Security & Access Control](#6-security--access-control)
7. [Advantages, Limitations & Roadmap](#7-advantages-limitations--roadmap)
- [Appendix](#appendix)
  - [D. Access & Account Handover Package](#d-access--account-handover-package)

---

## 1. System Overview

### 1.1 Purpose

The Seakuda server is the central data store for the battery assembly line's automated test data platform. It holds master data (models, BOM, employees, work orders), physical item genealogy, all station test results, release/revision records, and operations metrics.

The system is **not** a web application server. Each station runs a Windows desktop application that connects directly to PostgreSQL over the isolated production LAN.

### 1.2 Topology

```text
 Station PCs (Windows desktop applications)
   SkSB_BS   Battery sorting        ──┐
   SkSB_PC   Polarity check         ──┤
   SkSB_WD   Welding data           ──┤
   SkSB_BC   Barcode assembly       ──┤   direct PostgreSQL connections
   SkSB_FT   Functional test        ──┤   (each station has its own
   SkSB_HP   HiPot safety test      ──┤    least-privilege role)
   SkSB_Main Generic admin / trace  ──┘
                                         │
                                         ▼
   ┌─────────────────────────────────────────────────────────────┐
   │  seakuda-production-server (Ubuntu 26.04 LTS, 8 GB RAM)     │
   │  192.168.100.2:5432 — PostgreSQL 18.6, database production_db│
   │  Redis 127.0.0.1 (local)                                    │
   │  chrony NTP server for 192.168.100.0/24                     │
   │  backup / WAL archive / health checks / metrics cron        │
   └─────────────────────────────────────────────────────────────┘
                                         │
                                         ▼
   Jumpbox 192.168.100.99
   Grafana (running) / Metabase (application DB ready, business
   dashboards pending)
```

### 1.3 Server facts

| Item | Current value |
|---|---|
| Host | `seakuda-production-server` |
| OS | Ubuntu 26.04 LTS |
| Database | PostgreSQL 18.6, database `production_db` |
| Memory | 8 GB (purchase order specified 64 GB; actual is 8 GB) |
| Network | `192.168.100.2:5432`, isolated LAN `192.168.100.0/24`, no default gateway |
| Other services | Redis on `127.0.0.1`; API on port 8080 is planned only |
| Local tooling | PostgreSQL 18 + contrib, OpenSSH, ufw, cron, chrony |
| Time zone | Server OS/PostgreSQL stay on UTC; applications connect with `timezone=Asia/Kuala_Lumpur` |

### 1.4 Production data flow

```text
BS  Battery Sorting ── scan battery serial ──→ item (battery) + bs_result
PC  Polarity Check  ── scan same battery ───→ pc_result + pc_image
WD  Welding         ── scan welder Excel ───→ wd_result + wd_detail
BC  Assembly        ── scan product + BOM ──→ item (product) + composition
FT  Functional Test ── scan test unit ──────→ ft_result + ft_detail
HP  HiPot           ── scan product serial ─→ hp_result + hp_detail
BI  Burn-In         ── external software ───→ bi_result + bi_detail
```

- Model/battery path: `170000 BUB40-30` goes BS → WD (skips PC); `170004 BAT360-8` goes BS → PC → WD.
- A finished product exists as an `item` only after BC scans its printed 20-digit serial and BOM.
- Traceability: from a finished-product `item`, recursively follow `composition` to every physical item and its per-station results.
- Offline behaviour: BS, PC, FT and HP have local caches and/or upload queues; FT PCBA/Eng packages run without a database; BC requires the database to validate codes, so it suspends and resumes when the connection returns.
- Every result row in bs/pc/wd/ft/hp carries `revision_ver`, linking it to the `revision` ledger (software + test settings release).

### 1.5 Component status summary

| Component | Status |
|---|---|
| PostgreSQL `production_db` | Running — primary system of record |
| Redis (127.0.0.1) | Running — intended for planned API status cache |
| API on 8080 | Planned, not used by current station applications |
| Backup / WAL archiving / restore drill | Deployed and verified in operations docs |
| Metrics collection (ops tables) | Deployed via cron |
| Grafana | Running on jumpbox |
| Metabase | Application database `metabase_app` created; business dashboards not yet built |
| Burn-In (BI) ingestion | Tables and external interface defined; written by external BI software |

---

## 2. Services & Tools

### 2.1 Operating system and base tools

- Ubuntu Server 26.04 LTS, static IP `192.168.100.2/24`, no gateway/DNS (isolated layer-2 production network).
- OpenSSH server, `ufw`, `cron`, `chrony`, `curl`, `wget`, `git`, `net-tools`, `htop`.
- Firewall: SSH `22/tcp`, PostgreSQL `5432/tcp`, NTP `123/udp` from the production subnet as required.

### 2.2 PostgreSQL 18.6

Primary database service `production_db`.

Key configuration (8 GB RAM profile):

| Parameter | Value |
|---|---|
| `listen_addresses` | `'*'` |
| `shared_buffers` | 1 GB |
| `effective_cache_size` | 4 GB |
| `maintenance_work_mem` | 128 MB |
| `work_mem` | 8 MB |
| `max_connections` | 30 |
| `wal_level` | `replica` |
| `archive_mode` | `on` |
| `archive_timeout` | `1800s` (changed from 300s on 2026-11-18 to avoid excessive WAL segment creation) |
| `shared_preload_libraries` | `pg_stat_statements` |
| `log_min_duration_statement` | `500ms` |

Extensions/features in use: `pg_stat_statements` for query statistics; WAL archiving for point-in-time recovery.

Authentication in `pg_hba.conf`: `md5` for `127.0.0.1/32` and `192.168.100.0/24`.

### 2.3 Redis

- Installed and bound to `127.0.0.1` (and `::1`).
- Configured with `maxmemory 256mb`, `maxmemory-policy allkeys-lru`.
- Intended for the planned API status-cache path (`L1 Redis → L2 API memory → L3 rate-limited PostgreSQL query`). Current station applications connect directly to PostgreSQL and do not require Redis.

### 2.4 API (planned)

- Port 8080 is reserved for the planned backend API / Edge Agent architecture. It is not part of the current production data path.

### 2.5 Time synchronization (chrony)

- Server uses chrony against upstream (Canonical NTP via its network uplink), measured at stratum 3 with sub-millisecond offset.
- Server serves time to the production LAN:
  - `/etc/chrony/conf.d/seakuda-lan.conf`: `allow 192.168.100.0/24`
  - `ufw allow from 192.168.100.0/24 to any port 123 proto udp`
- Windows stations point `w32tm` at `192.168.100.2`. If the server loses upstream, it deliberately does not serve uncalibrated local time (clients see stratum 16).

### 2.6 Operations scripts (`db/ops/`, installed to `/usr/local/bin` on server)

| Script | Purpose |
|---|---|
| `backup_production_db.sh` | Daily `pg_dump` of `production_db` and `metabase_app` |
| `base_backup_if_due.sh` | Daily guard that runs `pg_basebackup` when the latest base backup is 8 days old |
| `prune_wal_archive.sh` | Daily cleanup of old WAL archives and old base backups |
| `check_backup_health.sh` | Hourly backup chain health check; writes `ops_backup_health` and logs |
| `restore_drill.sh` | Monthly restore of latest dump into `production_db_drill` for validation |
| `collect_ops_metrics.sh` | Every 5 minutes → `ops_metrics` |
| `collect_os_metrics.sh` | Every minute → `ops_os_metrics` |
| `collect_query_calls.sh` | Every 5 minutes → `ops_query_calls` (per-station role call counts) |
| `collect_station_health.sh` | Every minute → `ops_station_state` (ICMP liveness of station PCs) |
| `sync_backup_offsite.sh` | Offsite mirror template — written, not enabled (no offsite device) |
| `deploy_ops.sh` | One-shot deployment of backup/WAL archiving/monitoring |
| `register_revision.py` | Prints/writes a release revision ledger row |
| `check_specs.py` | Compares station settings fingerprint with the revision ledger |
| `export_pc_images.py` | Exports `pc_image` images with manifest for PC model training |
| `harden_roles.sql` | Returns database ownership from `seakuda` to `postgres` |

Windows helper scripts also exist under `db/ops/` for station health collection/installation (`collect_station_health.ps1`, `install_station_health.ps1`).

### 2.7 Dashboards

- `db/dashboards/grafana_datasource.yaml`: provisions PostgreSQL datasource (`uid=prod-db`).
- `db/dashboards/grafana_ops_dashboard.json`: operations dashboard (backup/recovery, data flow, DB health, host availability).
- `db/dashboards/grafana_production_overview.json`: production overview with 14 fixed-definition panels.
- `db/dashboards/metabase_queries.sql`: business queries (single-item trace, work orders/models, station quality, etc.).
- Jumpbox deployment templates and step-by-step instructions: `db/dashboards/jumpbox/`.

### 2.8 Station applications and Python environment

- Seven station apps under `apps/` (`SkSB_Main`, `SkSB_BS`, `SkSB_PC`, `SkSB_WD`, `SkSB_BC`, `SkSB_HP`, `SkSB_FT`) plus `BTS` (battery test station; source of the FT engine, packaged separately).
- Shared Python code under `shared/`: `activity_log.py`, `serials.py`, `battery_specs.py` + `data/battery_spec.json`, `release.py`.
- Unified dependencies in root `requirements.txt`; packaging via `build.bat`; build artifacts under `release/` (gitignored).
- Each station has its own `config.ini` (tracked in the repo; local on station machines) controlling database connection, devices, and station UI. The revision number lives in the `version.txt` beside the exe, which also carries VERSION and the changelog.

---

## 3. Database Design

### 3.1 Design principles

1. **One physical item = one `item` row.** Parts, batteries, and finished products share the same table; the serial number is unique.
2. **Genealogy is append-only in `composition`.** Installation rows carry `installed_at` / `installed_by`; removal fills `removed_at` / `removed_by`. History is never rewritten, so rework and reuse are traceable. A partial unique index guarantees one live parent per component.
3. **"What was produced" is in the database; "how to test" ships with the software.** Models/BOM/work orders/employees/items/results are in PostgreSQL; serial-number shape rules (`shared/serials.py`) and battery specs (`shared/data/battery_spec.json`) move with a release.
4. **Station semantics are explicit.** BS has no pass/fail (being recorded means passed); PC has no Fail (only manual `force_pass`); BS/PC/WD are fixed once measured (`battery_id` UNIQUE); FT and HP allow retesting because retest is normal for finished products/boards.
5. **Revisions make results explainable.** A revision is one release of software + test settings. Each result row stores `revision_ver`; a station refuses to start work without an integer `REVISION` in its `version.txt`, and its window title shows only that revision. The `revision` ledger holds `git_ref`, `changes`, and `settings_sha256`.
6. **Time is stored unambiguously.** All timestamp columns are `timestamptz`; the server stays on UTC; applications connect with `timezone=Asia/Kuala_Lumpur`; daily reporting uses generated local-date columns (`produced_on`, `welding_on`, `registered_on`) instead of `timestamp::date`.
7. **Rules are centralized.** "Which battery does this model use" is a single recursive view `model_battery`; serial rules live in one shared Python module; BOM definitions live in `bom_line`.

### 3.2 Schema overview (26 tables + 1 view)

| Group | Tables / view |
|---|---|
| Master data | `model`, `bom_line`, `employee`, `work_order`, `revision`, view `model_battery` |
| Physical items | `item`, `composition` |
| Results | `bs_result`, `pc_result`, `pc_image`, `wd_result`, `wd_detail`, `ft_result`, `ft_detail`, `hp_result`, `hp_detail`, `bi_result`, `bi_detail` |
| Operations | `ops_metrics`, `ops_backup_health`, `ops_query_calls`, `ops_os_metrics`, `ops_host_state`, `ops_station_state` |
| Pending drop | `battery_spec`, `serial_rule` (apps now read `shared/`; drop script waiting for all stations to switch) |

The authoritative DDL is `db/sql/schema.sql` (generated from `pg_dump --schema-only`, do not edit by hand; regenerate with `db/sql/regenerate_schema.py`). Seed master data is in `db/sql/seed_master_data.sql`; read-only preflight checks are in `db/sql/preflight_checks.sql`.

### 3.3 Master data and catalog

- **`model`**: `id, name, kind ∈ (part, battery, product)`. `id` is the 6-digit serial prefix; `kind` classifies the model. Battery models are `170000 BUB40-30`, `170004 BAT360-8`; products include `905051 BUB`, `905021 48V Battery`, `901050 UPS`, etc.
- **`bom_line`**: `(parent_model_id, component_model_id, quantity)`. Batteries are a BOM row rather than a special product column.
- **`employee`**: access flags for each station (`bs_access`, `pc_access`, `wd_access`, `bc_access`, `ft_access`, `hp_access`, `active`).
- **`work_order`**: `product_model_id`, `status`, `created_time`. One work order produces n units of one product model.
- **`revision`**: `(station, ver)` primary key, `released_at`, `git_ref`, `settings_sha256`, `app_version`, `changes`. Revision numbers are per station and start from 1; result joins must include `station`.
- **`model_battery` view**: recursive lookup of which battery a model ultimately uses, including through sub-products (e.g. `901050 UPS → 170000 BUB40-30` via `905051 BUB`).

### 3.4 Physical items and composition

- **`item`**: `id, serial UNIQUE, model_id, work_order_id (nullable), registered_at, registered_by`. Batteries are registered by BS before assembly; finished products are created by BC when their printed serial is assigned; parts are created on first scan in BC.
- **`composition`**: `id, parent_item_id, component_item_id, installed_at, installed_by, removed_at, removed_by`.
  - Each installation is one row; removal sets `removed_at` and preserves history.
  - `uq_composition_live` on `(component_item_id) WHERE removed_at IS NULL` ensures a component is in only one finished product at a time.
  - A removed and repaired component can be installed again.

### 3.5 Result tables and key rules

| Table | Key / uniqueness | Notes |
|---|---|---|
| `bs_result` | `id`, `battery_id UNIQUE → item.serial` | Per-cell voltage/resistance arrays + statistics; BS has no verdict. 20 legacy rows have NULL arrays and must not be deleted. |
| `pc_result` | `id`, `battery_id UNIQUE → item.serial` | `force_pass` records manual override of vision result. |
| `pc_image` | `pc_result_id PK` | One JPEG (`image_bytes`, ~49 kB) per PC inspection; images remain in DB by design. |
| `wd_result` | `id`, `battery_id UNIQUE → item.serial` | Header result; re-upload overwrites header and re-inserts detail rows (only station with UPDATE/DELETE grant). |
| `wd_detail` | `(wd_result_id, wd_num) PK` | One row per weld point with measurements; `result ∈ (OK, NG)`. |
| `ft_result` | `id`, `item_id → item.id`, `(item_id, produced_time)` UNIQUE | `test_type ∈ (PCBA, Functional)`; hangs off `item.id` because printed report numbers can lose digits. Retest allowed. |
| `ft_detail` | `(ft_result_id, step) PK` | Whole tester log line: device, action, command, result, measurement text fields, limits, response, info, test item/description. |
| `hp_result` | `id`, `product_serial → item.serial`, `(product_serial, produced_time)` UNIQUE | Finished-product HiPot result; retest allowed; does not create items. |
| `hp_detail` | `(hp_result_id, step) PK` | Per run: `test_kind ∈ (ACW, DCW, GB)`, set value, high limit, measured value, test time, pass. |
| `bi_result` | `id`, `item_id → item.id`, `(item_id, produced_time)` UNIQUE | Burn-In run header; written by external BI software via `seakuda_bi`; no `revision_ver`, records `bi_version`. |
| `bi_detail` | `(bi_result_id, sampled_at) PK` | Time-series sample rows (~5 s interval), many columns; value domains intentionally unchecked (managed by BI data dictionary). |

All result tables for bs/pc/wd/ft/hp carry `revision_ver`. Foreign keys on results default to refusing delete (avoid cascading deletion of test history).

### 3.6 Operations tables

- `ops_metrics`: periodic DB-level trends (connections, cache hit %, archive counts, DB size, per-station row counts).
- `ops_backup_health`: hourly backup health and restore-drill results.
- `ops_query_calls`: per-station read/write `pg_stat_statements` call counts snapshot.
- `ops_os_metrics`: disk free %, available memory, load averages.
- `ops_host_state`: host ping state.
- `ops_station_state`: station PC ping/RTT liveness (one row per station machine; FT/HP may have multiple PCs).

### 3.7 Roles and permissions

| Role | Purpose / access |
|---|---|
| `postgres` | Table/sequence owner; DDL, migrations, administrative work |
| `seakuda` | Broad CRUD role used by `SkSB_Main` (generic table editor) and operations scripts |
| `seakuda_bs/pc/wd/hp/bc/ft` | One least-privilege role per station: reads/writes only tables its code uses; no DDL/TRUNCATE. Only `seakuda_wd` has UPDATE on `wd_result` and DELETE on `wd_detail` |
| `seakuda_bi` | External Burn-In software: INSERT on `bi_result`/`bi_detail`, no UPDATE/DELETE; no SELECT on `bi_detail` |
| `dash_ro` | Read-only dashboard role with `pg_read_all_stats` |

Grant scripts: `db/sql/station_roles.sql` (includes a self-check query that must return 0 rows) and `db/sql/grant_app_privileges.sql`. DDL/migrations are always executed as the table owner (`postgres`).

Implementation note: `INSERT ... ON CONFLICT` and `INSERT ... RETURNING` require SELECT privilege on the target/read columns; least-privilege grants account for this.

### 3.8 Time handling

- Server OS and PostgreSQL session default: UTC.
- Applications explicitly set `-c timezone=Asia/Kuala_Lumpur` on connection because stations write local wall-clock time.
- Reporting by production day uses stored generated columns: `produced_on` (bs/pc/wd/ft), `welding_on` (wd_detail), `registered_on` (item). Do not use `timestamp::date` because it depends on the querying session timezone.

---

## 4. Backup & Recovery

### 4.1 Three-layer backup design

| Layer | Mechanism | Schedule / script | Location | Retention |
|---|---|---|---|---|
| 1. Daily logical backup | `pg_dump` of `production_db` and `metabase_app` | Daily 23:59 `backup_production_db.sh`, root cron | `/var/backups/postgresql/production_db/` | 14 days (older dumps auto-cleaned) |
| 2. Weekly physical base backup | `pg_basebackup` (tar, compressed, with manifest) | Sunday 23:59; plus daily 23:30 `base_backup_if_due.sh` guard when latest base is 8 days old | `/var/backups/postgresql/base/<date>/` | Latest base backups kept (`KEEP_BASE=2`), old ones pruned |
| 3. WAL archiving | Continuous WAL archive using `archive_command` | Continuous; `archive_timeout=1800s`; daily 23:40 `prune_wal_archive.sh` | `/var/backups/postgresql/wal/` | Kept for 14 days / until prior base backup window; older segments pruned |

The WAL archive + weekly base backup enable point-in-time recovery (PITR). The daily `pg_dump` supports simple full restore or single-table restore.

### 4.2 Automated verification

- **Hourly backup health check** (`check_backup_health.sh`, every hour at :20):
  - latest dump age, size, readability (`pg_restore -l`);
  - dump retention count (≥ 7);
  - latest base backup age (≤ 8 days);
  - `archive_mode`, WAL archive count, last archive time, archive volume (> `MAX_WAL_GB=40G` warns);
  - `pg_stat_archiver.failed_count` growth;
  - backup disk free percentage (≤ 20% warning, ≤ 10% critical).
  - Results go to `/var/log/pg_backup_health.log`, syslog tag `pg_backup_health`, and `ops_backup_health`; exit codes 0/1/2 = OK/WARN/CRIT.
- **Monthly restore drill** (`restore_drill.sh`, 1st of every month 03:17):
  - Restores the latest dump into temporary database `production_db_drill`.
  - Verifies table count, key row counts, and `composition` uniqueness, then drops the temporary database (never touches production).
  - Logs to `/var/log/pg_restore_drill.log`; writes PASS/FAIL into `ops_backup_health`.
  - First drill passed on 2026-10-19: 153 items, 9130 `ft_detail` rows, matching production.
- Other logs: `/var/log/pg_backup.log`, `/var/log/pg_basebackup.log`, `/var/log/pg_prune_wal.log`.

### 4.3 Recovery procedures

1. **Full restore to a new database** (safest for data recovery):
   ```bash
   sudo -u postgres createdb production_db_restore
   sudo -u postgres pg_restore -d production_db_restore /var/backups/postgresql/production_db/production_db_YYYY-MM-DD_HHMM.dump
   ```
   Use `--clean --if-exists` when restoring into an existing database.
2. **Single-table restore**:
   ```bash
   sudo -u postgres pg_restore -d production_db_restore -t employee <dump>
   ```
   Export/import into production manually to avoid overwriting unrelated data.
3. **Point-in-time recovery (PITR)**: stop PostgreSQL, preserve current data directory, extract the base backup, configure `restore_command`, `recovery_target_time`, and `recovery_target_action='promote'` in `postgresql.auto.conf`, create `recovery.signal`, fix ownership/permissions, start and observe recovery log. Full step-by-step commands are in `db/docs/ENGINEER_GUIDE.txt` §4.3.

### 4.4 Backup limitations

- **No offsite backup yet**: backups live on the same server; `sync_backup_offsite.sh` is ready but there is no NAS/spare machine and no cron installed.
- **No standby server / streaming replication**: single-server design; failure requires downtime and restore.
- **Recovery drill target is a temporary database on the same server**: it validates backup integrity and schema/data consistency, not full bare-metal recovery on separate hardware.

---

## 5. Monitoring & Operations

### 5.1 Database monitoring

- **Slow queries**: `pg_stat_statements` (preloaded); queries available by total or mean execution time. `log_min_duration_statement = 500ms` writes slow SQL to `/var/log/postgresql/postgresql-18-main.log`.
- **Health SQL examples**: cache hit ratio (target > 99%), connection count vs `max_connections` (30), active/long-running queries, table sizes, archive status (`pg_stat_archiver.failed_count` must stay 0), dead tuples/autovacuum status.
- **Table growth**: `wd_detail` and `bs_result` are expected to grow fastest; image bytes add to `pc_image`.

### 5.2 Metrics collection schedule

| Collector | Schedule | Destination | Data |
|---|---|---|---|
| `collect_ops_metrics.sh` | Every 5 min | `ops_metrics` | connections, cache hit %, archived/failed counts, DB size, row counts (bs/pc/wd/wd_detail/ft) |
| `collect_os_metrics.sh` | Every 1 min | `ops_os_metrics` | `df`, free memory, load averages |
| `collect_query_calls.sh` | Every 5 min | `ops_query_calls` | per-station role read/write calls from `pg_stat_statements` (proxy metric, not rows read) |
| `collect_station_health.sh` | Every 1 min | `ops_station_state` | ICMP ping/RTT liveness per station machine (bs/pc/wd/bc in script config; FT/HP may have multiple PCs) |
| `check_backup_health.sh` | Hourly at :20 | `ops_backup_health` + logs | backup age/readability/disk/archive status |
| `restore_drill.sh` | Monthly 1st at 03:17 | `ops_backup_health` + log | restore drill PASS/FAIL |

### 5.3 Dashboards

- Grafana datasource provisioning and two dashboards are in `db/dashboards/`; Grafana is reported running on the jumpbox.
- Metabase queries and application database script are provided; business dashboards are still pending (`metabase_app` created, no business dashboards yet).
- Jumpbox installation follows `db/dashboards/jumpbox/README.md`.

### 5.4 Routine operations checklist

- **Daily**: check `/var/log/pg_backup.log` for errors and today's `.dump`; `pg_stat_archiver.failed_count = 0`; disk headroom sufficient.
- **Weekly**: check `pg_basebackup` logs (`/var/log/pg_basebackup.log`); review new slow queries in `pg_stat_statements`.
- **Monthly**: review table growth (`wd_detail`, `bs_result`), dead tuples/autovacuum; automatic restore drill result.
- **Quarterly**: manual restore/recovery exercise and confirm `db/sql/schema.sql` matches the live schema.

### 5.5 Server-side time synchronization

Covered in §2.5; chrony serves the production LAN so station timestamps align with the database even though the server session timezone is UTC.

---

## 6. Security & Access Control

### 6.1 Network controls

- Production LAN is isolated (`192.168.100.0/24`, no gateway); server only reachable from the internal network.
- `ufw` allows required services (SSH 22/tcp, PostgreSQL 5432/tcp, NTP 123/udp from production LAN).
- `pg_hba.conf` allows `md5` authentication for loopback and `192.168.100.0/24`.
- `listen_addresses='*'` is currently used; narrowing it or restricting `pg_hba` to specific station/API hosts is a possible hardening step.

### 6.2 Authentication and authorization

- Separate PostgreSQL roles per station (`seakuda_bs/pc/wd/hp/bc/ft`) with least privilege; `SkSB_Main` uses the broad `seakuda` role because it is a generic table editor.
- DDL/migrations/grants run as `postgres`; application roles have no structural privileges and no DDL/TRUNCATE.
- `seakuda_bi` has only the minimum privileges for the external Burn-In software; `dash_ro` is read-only for dashboards.
- `db/ops/harden_roles.sql` is provided to move database ownership from `seakuda` to `postgres` so a stray click in the generic editor cannot DROP a table (verify it has been applied as part of go-live).
- Application account permissions are verified by a self-check query at the end of `db/sql/station_roles.sql` (must return 0 rows).

### 6.3 Known security debt and risks

1. **Plaintext credentials**: shared passwords appear in tracked `config.ini` files and git history (including old repositories and `db/docs/PostgreSQL.txt`). The `postgres` password was temporarily set during migration and should be rotated; rotation is listed as a high-priority TODO in `README_CN.md` §8.
2. **Broad role for `SkSB_Main`**: intentional for generic table editing; `harden_roles.sql` reduces risk of structural damage.
3. **Transport security**: current documented auth is `md5` over the LAN; TLS for PostgreSQL is not described as configured.
4. **Backups contain all data**: backup files include images and business data; protect file permissions and consider offsite protection/encryption.
5. **Least-privilege deployment on station PCs**: server-side roles are created, but station machines must use their `seakuda_<station>` config at deployment time (tracked in go-live TODO).

Management guardrails include `preflight_checks.sql` read-only checks, schema generated from the database, migration scripts always run as the table owner, and revision registration via `db/ops/register_revision.py`.

---

## 7. Advantages, Limitations & Roadmap

### 7.1 Advantages

1. **Single source of truth with full traceability**: unified `item` + append-only `composition` provides end-to-end genealogy (product → sub-assembly → battery → cell/weld/PC data → station results) and preserves rework/replacement history.
2. **Database-enforced integrity**: foreign keys, live-composition unique index, BOM definitions, recursive `model_battery` view, and station-specific result constraints prevent inconsistent data across stations.
3. **Auditable, explainable results**: every result carries `revision_ver`; the `revision` ledger records software version, git reference, settings fingerprint, and change description. Configuration changes require a new revision.
4. **Production resilience**: most stations support offline operation with local caches/upload queues and local archives; FT PCBA/Eng can run standalone; no data loss when the database is temporarily unreachable (BC suspends/resumes by design).
5. **Mature operations discipline**: three-tier backup (dump + base + WAL/PITR), hourly health checks, monthly restore drills, WAL pruning, NTP time service, slow-query logging, metrics collection, and dashboards.
6. **Engineering reproducibility**: schema DDL, migrations, seeds, preflight checks, operations scripts, dashboards, and station code are versioned in one monorepo; a new database can be rebuilt from scripts.
7. **Low footprint for current scale**: runs on a single 8 GB server; current data volume is small, cache hit ratio ~99.9%, and backups/checks operate with minimal overhead.

### 7.2 Limitations and risks

| Area | Limitation / risk | Current mitigation / note |
|---|---|---|
| Availability | Single server; no standby, streaming replication, or automatic failover | Backups + health checks + PITR; recovery requires downtime |
| Backup | No offsite copy; backups on same server/disk | `sync_backup_offsite.sh` template ready; needs NAS/spare machine |
| Capacity | Actual 8 GB RAM vs 64 GB ordered; `max_connections=30` | Fine for current small data; planned upgrade to 64 GB profile (shared_buffers 16 GB, effective_cache 48 GB, etc.) |
| Security | Plaintext credential history, `postgres` password rotation pending; broad `seakuda` role for Main; `listen_addresses='*'` | Least-privilege station roles; review/rotate credentials; narrow listen/pg_hba as needed |
| Data storage | PC images stored in database (`pc_image.image_bytes`) | Simplifies sync; backup size grows (~49 kB/image); export/training tool exists (`export_pc_images.py`) |
| Process controls | Multiple open work orders per product model allowed by convention, not DB constraint; `composition` prevents self-reference but not multi-level cycles | Manual cleanup; preflight checks; document conventions; could add constraints later |
| Station behaviour | BS/PC/WD results are fixed once measured (no retest); BC cannot work without DB; FT/HP allow retest | Intentional design; documented in `production_flow.md` |
| Dashboards | Grafana running; Metabase business dashboards pending; some ops metrics missing (e.g. BI row counts in `ops_metrics`, BI in Main unit history) | Data tables and scripts ready; follow-up work |
| Deployment | Manual packaging/config per station; station machine config updates pending; revision registration is manual script | `build.bat`, `config.ini` tracked in repo, `register_revision.py`; go-live checklist in `README_CN.md` §8 |
| Data model history | Some legacy tables still listed in schema (`battery_spec`, `serial_rule`) pending drop after all stations switch; historical NULL arrays in `bs_result` | Drop migration script ready; database comments explain; do not delete rows |

### 7.3 Roadmap / recommendations

**High priority**
1. Rotate `postgres` and shared application credentials; remove plaintext secrets where possible; verify `harden_roles.sql` applied.
2. Complete station-machine deployment: ensure each machine uses `seakuda_<station>` config and latest packages; verify HiPot operator access and production flow on site.
3. Complete offsite backup once NAS/spare hardware is available; enable `sync_backup_offsite.sh` and monitor it.
4. Finish dashboard delivery (Metabase business dashboards; Grafana Ops/Overview in use) and verify alerting/reporting needs.

**Medium priority**
5. Plan for high availability: standby server / streaming replication or at least a documented restore-on-spare procedure with target RTO.
6. Upgrade memory to 64 GB when hardware alignment happens; retune PostgreSQL parameters per `ops_setup.md`; revisit `listen_addresses`/`pg_hba` narrowing.
7. Add BI metrics to `ops_metrics` and BI history to `SkSB_Main` if required; consider image archival/export policy as data grows.

**Lower priority / hygiene**
8. Evaluate multi-level composition cycle enforcement and work-order uniqueness constraints if operating rules remain stable.
9. Add PostgreSQL TLS if security policy requires; review backup encryption/access controls.

---

## Appendix

### A. Quick commands (run on server unless noted)

```sql
-- version and uptime
SELECT version();
SELECT pg_postmaster_start_time();

-- tables / view / constraints / indexes
\dt
\dv
SELECT conrelid::regclass, conname, pg_get_constraintdef(oid)
FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1,2;
SELECT tablename, indexname FROM pg_indexes
WHERE schemaname='public' ORDER BY 1,2;

-- archive health (failed_count must be 0)
SELECT archived_count, failed_count, last_archived_time FROM pg_stat_archiver;

-- cache hit ratio (target >99%)
SELECT round(100.0*blks_hit/(blks_hit+blks_read),2) AS hit_pct
FROM pg_stat_database WHERE datname='production_db';

-- slow queries
SELECT query, calls, mean_exec_time, total_exec_time
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
```

```bash
# service status and logs
systemctl status postgresql
sudo tail -n 50 /var/log/postgresql/postgresql-18-main.log

# backup / health / drill logs
sudo tail -n 20 /var/log/pg_backup_health.log
sudo tail -n 20 /var/log/pg_restore_drill.log
ls -lh /var/backups/postgresql/production_db/ | tail

# manual backup / health check / restore drill
sudo /usr/local/bin/backup_production_db.sh
sudo /usr/local/bin/check_backup_health.sh
sudo /usr/local/bin/restore_drill.sh

# NTP status
chronyc tracking
```

### B. Repository document and script map

| Path | Contents |
|---|---|
| `README_CN.md` / `README_ENG.md` | Master overview, file inventory, change history, design decisions, TODO |
| `db/docs/ENGINEER_GUIDE.txt` | Deploy from scratch, migrations, backup/restore/PITR, monitoring, FAQ, security notes |
| `db/docs/ops_setup.md` | Backup/NTP/parameter details and current deployment settings |
| `db/docs/production_flow.md` | Station flow, serial number rules, upstream dependencies, known exceptions |
| `db/docs/revision_policy.md` | Release/revision process and verification |
| `db/docs/PROJECT_NOTES.txt` | Project history, decisions, pitfalls |
| `db/sql/schema.sql` | Authoritative DDL (26 tables + 1 view; generated) |
| `db/sql/README.md` | SQL script index and rebuild steps |
| `db/sql/migrations/` | Historical migrations (all applied to production) |
| `db/sql/station_roles.sql`, `grant_app_privileges.sql` | Role creation and grants |
| `db/sql/preflight_checks.sql` | Read-only data checks |
| `db/ops/` | Backup, WAL pruning, health checks, restore drill, metrics collection scripts |
| `db/dashboards/` | Grafana/Metabase configuration and jumpbox packages |
| `shared/` | Cross-app rules: `serials.py`, `battery_specs.py` + `data/battery_spec.json`, `release.py`, `activity_log.py` |

### C. Glossary

- **Station**: desktop application/process at the physical production line (BS, PC, WD, BC, FT, HP; plus Main admin and BTS).
- **Item**: one physical object with a barcode/serial (battery, part, finished product).
- **Composition**: append-only parent/child relationship table recording which component is installed in which finished product, with time and operator.
- **Model**: catalog entry with 6-digit id prefix and kind `part`/`battery`/`product`.
- **BOM (`bom_line`)**: spec list of component models and quantities for a model.
- **Model battery (`model_battery` view)**: recursive answer to "which battery does this model ultimately contain".
- **Revision**: one release of station software + its test settings; recorded in `revision` and referenced by `revision_ver` on result rows.
- **PITR**: point-in-time recovery, using base backup + WAL archive.
- **WAL**: PostgreSQL write-ahead log; archived continuously for recovery.
- **RPO/RTO**: recovery point objective / recovery time objective. These are not formally defined yet. A daily `pg_dump` alone could lose up to 24 hours of data; base backup + WAL archiving with `archive_timeout = 1800s` reduces that window, but backups currently reside on the same server (no offsite/standby), so total-loss scenarios are not covered.

### D. Access & Account Handover Package

This appendix is the access/account handover checklist. **It contains no passwords, keys, or tokens.** Real credentials must be handed over separately through an approved password vault or sealed handover record; this repository is version-controlled and shared.

#### D.1 Handling rules

1. Never commit, chat, or email plaintext credentials. Store them in the company password manager / vault (`[TO FILL: vault name/location]`), with a sealed emergency copy only if company policy requires it.
2. This document lists only **where** access exists, **which account/role** is used, and **where its credential is stored**.
3. Treat all credentials that currently appear in tracked `config.ini` files, git history, old GitHub repositories, and `db/docs/PostgreSQL.txt` as **exposed**. Rotate them as part of handover; do not reuse them.
4. After handover, revoke the outgoing engineer's OS accounts, SSH keys, RDP access, dashboard accounts, switch access, and repository access; rotate every shared credential.
5. Record the rotation date and vault owner in the handover sign-off.

#### D.2 Access and account inventory (complete all `[TO FILL]` cells during handover)

| Asset / entry point | Address / URL | Account / role | Credential storage (fill in) | Notes |
|---|---|---|---|---|
| Production server shell | `192.168.100.2`, TCP 22 (LAN only) | Linux admin user: `[TO FILL]`; sudo enabled | `[vault entry]` | Normally reached by RDP to jumpbox `192.168.100.99`, then SSH to `192.168.100.2`. Verify with `hostnamectl` and `systemctl status postgresql` |
| PostgreSQL — admin / DDL | `192.168.100.2:5432` | `postgres` | `[vault entry]` | Table owner; migrations, grants, restore; password rotation pending (`README_CN.md` §8) |
| PostgreSQL — Main / ops | `192.168.100.2:5432` | `seakuda` | `[vault entry]`; currently also in tracked `apps/SkSB_Main/config.ini` | Broad CRUD for generic table editor and ops scripts; rotate |
| PostgreSQL — station roles | `192.168.100.2:5432` | `seakuda_bs`, `seakuda_pc`, `seakuda_wd`, `seakuda_hp`, `seakuda_bc`, `seakuda_ft` | Each station's `config.ini`; `[vault entry]` | Least privilege per station; confirm each station PC uses its own role |
| PostgreSQL — external BI | `192.168.100.2:5432` | `seakuda_bi` | `[vault entry / BI colleague]` | External Burn-In software: INSERT only on `bi_result` / `bi_detail` |
| PostgreSQL — dashboards | `192.168.100.2:5432` | `dash_ro` | `[vault entry]`; jumpbox Grafana/Metabase provisioning files | Read-only + `pg_read_all_stats`; `statement_timeout=30s` |
| Redis | `127.0.0.1:6379` (server local only) | `[TO FILL]` | `[vault entry]` | Reserved for planned API cache; current stations do not require it |
| Jumpbox (Windows) RDP | `192.168.100.99` (wired: test LAN; WiFi: office network) | Windows account: `[TO FILL]` | `[vault entry]` | RDP restricted to office subnet; only engineering entry point into the test LAN |
| Grafana | `http://localhost:3000` on jumpbox; `http://<jumpbox-office-IP>:3000` from office | Grafana admin: `[TO FILL]` | `[vault entry]` | Change initial/default admin password; dashboards under `Production` folder |
| Metabase | `http://localhost:3001` on jumpbox; `http://<jumpbox-office-IP>:3001` from office | Metabase admin: `[TO FILL]` | `[vault entry]` | Application database is `metabase_app` |
| Grafana SMTP alerting | SMTP host/from: `[TO FILL]` | `[TO FILL]` | `[vault entry]` | Configure `C:\dashboards\alerting\backup_alerts.yaml` + `grafana.ini [smtp]` |
| Source repository | monorepo remote `[TO FILL]`; legacy `github.com/Cyen-L/*` | `[TO FILL]` | Credential helper / vault | Handover repo access; note BTS directory source availability (see §7.2) |
| Core switch (Ruijie `RG-NBS3200-24GT4XS-P-V2`) | `http://192.168.100.251/24` | admin: `[TO FILL]` | `[vault entry]` | ACL `ACL_Produce`; no default gateway on production LAN |
| Access switches (Ugreen) | `192.168.100.252` / `.253` / `.254` (verify count on site) | admin: `[TO FILL]` | `[vault entry]` | L2 port isolation; verify actual switch-to-IP mapping on site |
| External Burn-In (BI) software owner | N/A | `[name / company / contact]` | N/A | Owns aging software that writes `bi_result` / `bi_detail` via `seakuda_bi` |
| Equipment support contacts | N/A | `[AT526B, GPT-9804, MCP2221, PC camera, etc.]` | N/A | Vendor support names/contacts and device serial numbers |

**Station PC inventory** (also see §7.2 "As-built restrictions": repository config is not proof of machine config):

| Station | Hostname / IP | Local admin account | App / version / revision / variant | Devices / ports | Local data & archive path | Notes |
|---|---|---|---|---|---|---|
| BS | `192.168.100.101` (from `collect_station_health.sh`; confirm) | `[TO FILL]` | `[TO FILL]` | AT526B + COM/USB details | `[TO FILL]` | Battery sorting |
| PC | `192.168.100.102` | `[TO FILL]` | `[TO FILL]` | Camera / detection backend | `[TO FILL]` | Polarity check |
| WD | `192.168.100.103` | `[TO FILL]` | `[TO FILL]` | Welder Excel source path | `[TO FILL]` | Welding |
| BC | `192.168.100.104` | `[TO FILL]` | `[TO FILL]` | Barcode scanner | `[TO FILL]` | Assembly |
| FT | `[TO FILL: one or more PCs]` | `[TO FILL]` | `[TO FILL]` | Test instruments / boards | `data\`, `data\pcba\`, `result\` | FT has multiple PCs and variants |
| HP | `[TO FILL: one or more PCs]` | `[TO FILL]` | `[TO FILL]` | GPT-9804 HiPot tester | local archive path | Two stations in one app (`hipot` / `ground`) |
| Main / admin PC(s) | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` | N/A | N/A | Uses `seakuda` role |
| BTS (if deployed) | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` | Test hardware | `[TO FILL]` | Confirm whether currently in production use |

#### D.3 Handover checklist / sign-off

**Before handover**

- [ ] Vault created and shared with incoming engineer; vault name/location recorded: `[TO FILL]`
- [ ] All access rows in D.2 and station PC inventory completed (including FT/HP multiple PCs)
- [ ] Contact list completed: system owner, production line/shift owner, network admin, BI colleague, equipment vendors (see D.4)
- [ ] Outgoing engineer demonstrates: SSH + sudo on server; `psql` as `postgres`, `seakuda`, `dash_ro`; RDP to jumpbox; Grafana/Metabase login; ping/collector view for station PCs; reading `/var/log/pg_backup_health.log`

**During handover**

- [ ] Walk through `README_CN.md`/`README_ENG.md`, `db/docs/ENGINEER_GUIDE.txt`, `db/docs/ops_setup.md`, `db/docs/production_flow.md`, `db/docs/revision_policy.md`, and this document
- [ ] Review known limitations/security debt (§6.3, §7.2) and go-live TODO (`README_CN.md` §8)
- [ ] Confirm current deployed build/revision/config on each station PC versus repository state
- [ ] Confirm which dashboards exist vs pending (Grafana running; Metabase business dashboards pending)

**After handover**

- [ ] Rotate `postgres`, `seakuda`, all `seakuda_<station>`, `seakuda_bi`, and `dash_ro` passwords; update station PC `config.ini`, jumpbox Grafana/Metabase provisioning files, and vault
- [ ] Rotate Redis credential (if configured) and network switch admin passwords; change any default vendor/device passwords
- [ ] Revoke outgoing engineer's SSH keys, OS/RDP accounts, dashboard accounts, switch access, and repository access
- [ ] Re-verify: station apps connect and can perform a test/record; Grafana and Metabase refresh; backup health script runs; archive check returns `failed_count = 0`

#### D.4 Escalation and contacts (complete during handover)

| Role | Name | Primary contact | Backup contact |
|---|---|---|---|
| System owner / product owner | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` |
| Production line / shift supervisor | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` |
| Network / switch administrator | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` |
| BI application maintainer | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` |
| Server / hardware vendor support | `[TO FILL]` | `[TO FILL]` | `[TO FILL]` |

#### D.5 Known credential-handling notes

- `apps/*/config.ini` and historical docs/Git history contain plaintext credentials; treat them as compromised and rotate during handover.
- `db/docs/PostgreSQL.txt` is a legacy planning document and includes historical default/device credentials; use it only for topology/ACL context, and rotate any device passwords that still match its defaults.
- Never add new secrets to this document or any other repository file; update the vault instead.
