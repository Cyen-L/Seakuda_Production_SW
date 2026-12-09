# Burn-In result feed - the interface the BI software codes against

Burn-In (BI) is the one station whose results are not written by an application in this
repository. A colleague's software drives the aging rack, produces one CSV per run (one
row every ~5 s) and inserts the rows straight into `production_db` as role `seakuda_bi`.

This file is the contract that software is built against. It is the document to hand to
whoever maintains that software - it is written for them, not for this repository's
operators.

Where the two sides live:

| Side | Where |
|---|---|
| Tables | `db/sql/migrations/burn_in_tables_migration.sql` (applied 2026-12-09) |
| Role and grants | `db/sql/station_roles.sql`, section 8 (`seakuda_bi`) |
| Table descriptions | `README.md` section 4, rows `bi_result` / `bi_detail` |
| The BI software | outside this repository |

If the column list changes, change it in the migration and in this file together: the
software reads this file, the database enforces the migration.

---

## 1. CONNECTION

```
  host      192.168.100.2
  port      5432
  database  production_db
  user      seakuda_bi
  password  seakuda_bi
```

The Burn-In PC must be on 192.168.100.0/24 - the server accepts that whole /24 already,
nothing else has to be opened.

SESSION TIME ZONE - read this before writing any time value. The server runs UTC. Every
timestamp column is `timestamp with time zone`, so a bare local wall-clock string is read
as UTC and lands 8 hours away from when it happened. Do one of these two, never neither:

(a) set the session zone on connect, e.g. libpq / psycopg2

```
options='-c timezone=Asia/Kuala_Lumpur'
```

DSN:

```
host=192.168.100.2 port=5432 dbname=production_db user=seakuda_bi
options='-c timezone=Asia/Kuala_Lumpur'
```

(b) send every timestamp with an explicit offset, e.g. `2026-12-08 18:46:04+08`

Privileges: SELECT on `employee` / `item` / `bi_result`; INSERT on `bi_result` /
`bi_detail`. There is NO UPDATE and NO DELETE. A run is written once; a wrong row is
corrected on our side, not by the software.

Note: `bi_detail` is INSERT-only - it has no SELECT. That is deliberate, not a grant that
was forgotten. This login can confirm a run is stored through

```sql
SELECT id FROM bi_result WHERE item_id = ? AND produced_time = ?;
```

which is all the idempotency check needs (see 5.1). Reading samples back is a reporting
job done on our side; if you need the rows for your own checking, keep your CSV - the
database is not the place to read them from. A `permission denied for table bi_detail`
on SELECT is expected; report it only if an INSERT fails.

## 2. THE TWO TABLES

| Table | Holds |
|---|---|
| `bi_result` | one row per run - one aging / burn-in session of one unit |
| `bi_detail` | one row per sample inside that run - the CSV, one row every ~5 s |

A run of a few hours is tens of thousands of detail rows. Both are written in ONE
transaction, after the run has finished - nothing is written while the rack is running.
If the software dies mid-write, the transaction rolls back and the run leaves no row at
all; re-send it afterwards.

## 3. bi_result - ONE ROW PER RUN

| column | required | type | meaning |
|---|---|---|---|
| `id` | NO | bigint | generated; never send it |
| `employee_id` | optional | varchar(255) | operator badge number = `employee.id`, e.g. `003` (NOT `employee.name` - names repeat). NULL when nobody is signed in |
| `item_id` | YES | bigint | `item.id` of the unit under test. Resolve the scanned serial first: `SELECT id FROM item WHERE serial = %s;` If that returns no row the unit was never registered (BC registers it); do NOT insert - the foreign key would refuse it anyway |
| `produced_time` | YES | timestamptz | when the run STARTED (no default in the table) |
| `finished_at` | optional | timestamptz | when the run ENDED. NULL = the run did not finish (aborted, or still running) |
| `pass` | YES | boolean | overall verdict of the run (see 7.3) |
| `bi_version` | optional | varchar(32) | your software's own version, e.g. `2.0.1` |
| `produced_on` | NO | date | generated from `produced_time`; never send it |

Uniqueness: one row per `(item_id, produced_time)`. Re-sending the same run must be
caught by a look-up, see 5.1.

## 4. bi_detail - ONE ROW PER SAMPLE

`bi_result_id` is the id returned by the header insert. `sampled_at` is required. EVERY
reading column is nullable - the CSV does log blanks (a value the rack could not read,
3-4 rows in 200). Send NULL for a blank, never 0.

| column | CSV column | type | unit / conversion |
|---|---|---|---|
| `sampled_at` | `time` | timestamptz | with zone (see 1) |
| `phase` | `phase` | varchar(32) | as logged |
| `cycle` | `cycle` | integer | as logged (sample: 0) |
| `run_status` | `status` | varchar(32) | as logged |
| `battery_voltage` | `vbat_V` | numeric(6,2) | V |
| `battery_current` | `ibat_A` | numeric(6,2) | A, sign as you define it |
| `stack_voltage` | `stack_V` | numeric(6,2) | V |
| `soc` | `soc_pct` | smallint | % |
| `soh` | `soh_pct` | smallint | % |
| `internal_temp` | `int_temp_C` | numeric(5,2) | degC |
| `max_cell_temp` | `max_cell_temp_C` | numeric(5,2) | degC |
| `cell_max` | `cell_max_mV` | integer | mV |
| `cell_min` | `cell_min_mV` | integer | mV |
| `fcc` | `fcc_mAh` | integer | mAh |
| `rc` | `rc_mAh` | integer | mAh |
| `bms_cycle_count` | `cc` | integer | the BMS's own cycle counter (NOT the same as `cycle`) |
| `fet_status` | `fet_status` | integer | decimal |
| `bms_status` | `batt_status` | integer | decimal (sample: 1416) |
| `gauging_status` | `gauging_status` | integer | **CSV logs hex `0x0040`: convert to the integer 64** |
| `fw_flags` | `fw_flags` | integer | **CSV logs hex `0x001`: convert to the integer 1** |
| `charger_status` | `charge_stat` | integer | decimal (sample: 4, blank early on) |
| `fc` | `FC` | boolean | 1 -> true, 0 -> false, blank -> NULL |
| `fd` | `FD` | boolean | same |
| `vdq` | `VDQ` | boolean | same |
| `edv2` | `EDV2` | boolean | same |
| `edv1` | `EDV1` | boolean | same |
| `edv0` | `EDV0` | boolean | same |
| `fccx` | `FCCX` | boolean | same |

Two CSV columns are deliberately NOT stored, because they are derived on every row:

```
max_cell_volt_V  = cell_max_mV / 1000
cell_delta_mV    = cell_max_mV - cell_min_mV
```

Keep them in your own CSV; the database does not need them.

Uniqueness: `(bi_result_id, sampled_at)`. Two samples at the same instant is a fault - the
insert fails loudly instead of one being dropped silently.

## 5. HOW TO WRITE - THE WHOLE RUN IN ONE TRANSACTION

Order, after the run has ended.

**5.1 Is this run already in?** (idempotency - always do this first)

```sql
SELECT id FROM bi_result WHERE item_id = %s AND produced_time = %s;
```

If a row comes back, the run is already stored: skip it entirely, do not insert a second
one.

**5.2 Header** (`pass` and `finished_at` are known by now)

```sql
INSERT INTO bi_result (employee_id, item_id, produced_time, finished_at,
                       pass, bi_version)
VALUES (%s, %s, %s, %s, %s, %s)
RETURNING id;
```

**5.3 All samples**, one multi-row INSERT (or `executemany`) - do not open a second
transaction, and do not commit between rows

```sql
INSERT INTO bi_detail (bi_result_id, sampled_at, phase, cycle, run_status,
                       battery_voltage, battery_current, soc, internal_temp,
                       max_cell_temp, fet_status, bms_status, stack_voltage,
                       cell_max, cell_min, fcc, rc, gauging_status,
                       fc, fd, vdq, edv2, edv1, edv0, fccx,
                       bms_cycle_count, soh, fw_flags, charger_status)
VALUES (%s, %s, ...), (%s, %s, ...), ...;
```

**5.4 COMMIT** once.

(`%s` = placeholder; use your driver's style.)

## 6. RULES AND RESTRICTIONS

1. Insert BY COLUMN NAME, never by position - two CSV columns have no home here.
2. Write AFTER the run ends, in one transaction. Do not stream samples into the database
   while the rack is running: `pass` / `finished_at` are only known at the end.
3. Do NOT use `ON CONFLICT` on `bi_detail`. A duplicate sample is a data fault and must
   fail, not be ignored. The idempotency that matters is 5.1 (the header).
4. Do not touch `id` / `produced_on`: both are generated.
5. Send a blank reading as NULL, not as 0 or an empty string.
6. One run = one header row. If you re-run the same unit later (repair), that is a second
   header with its own `produced_time`; the old one stays.

## 7. STILL TO CONFIRM (needed for reports, not for inserting)

The database deliberately has no CHECK on these - your vocabulary is yours to change. But
we need the values to read the data later.

1. The full set of `phase` and `run_status` values, and what the five status words
   (`fet_status` / `bms_status` / `gauging_status` / `fw_flags` / `charger_status`) decode
   to. Seen in the first sample: `phase = charge | idle`, `run_status = RUNNING | IDLE`.
2. Is one "4-cycle" run ONE header with `cycle` 0..3 inside, or four headers? (The unique
   key allows either; reports need to know which.)
3. Who decides `pass`, and on what limits? If your software decides it, just say so - and
   tell us whether an aborted run is written as `pass=false` + `finished_at` NULL, or not
   written at all.
4. Sample gaps: the first sample has 5 s between rows mostly, but 1, 6, 7 and 24 s appear.
   Is that ordinary jitter, or dropped samples?
5. `battery_voltage` vs `stack_voltage`: confirm which side measures which (they differ,
   e.g. 45.91 vs 46.35), and what the sign of `battery_current` means.
