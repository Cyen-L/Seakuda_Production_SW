-- station_roles.sql
-- One least-privilege login role per workstation, so a station can only touch
-- what its own code actually touches. Replaces the single wide-open "seakuda"
-- role for the six stations and the Burn-In feed; SkSB_Main keeps "seakuda"
-- (see the note at the end).
--
-- The privileges below are not guesses: each one was read out of the app's own
-- SQL (file and line noted per station). Only two places in the whole repo need
-- a privilege beyond SELECT/INSERT, and both are in SkSB_WD:
--   apps/SkSB_WD/database.py:240  ON CONFLICT (battery_id) DO UPDATE SET  -> UPDATE
--   apps/SkSB_WD/database.py:248  DELETE FROM wd_detail WHERE wd_result_id -> DELETE
-- Everything else inserts with ON CONFLICT ... DO NOTHING and never modifies a row.
--
-- Two SQL features need SELECT on the target table as well, and neither is
-- obvious from the word "INSERT", so a table a station only writes to still
-- belongs in that station's SELECT list when its insert uses one:
--   INSERT ... ON CONFLICT ... DO NOTHING   -> SELECT on the table
--   INSERT ... RETURNING <col>              -> SELECT on the returned columns
-- (missed for hp_detail until 2026-10-15: the station wrote nothing and every
--  pass went to the local queue with "permission denied for table hp_detail".)
--
-- Run as postgres on the server:
--   sudo -u postgres psql -d production_db -f db/sql/station_roles.sql
--
-- Then set each password. They are deliberately NOT in this file: it is
-- committed, and a role with no password cannot log in at all, so there is no
-- way to leave a placeholder password behind by forgetting to change it.
--   sudo -u postgres psql -d production_db
--   \password seakuda_bs      (psql prompts twice, and stores it hashed)
--   \password seakuda_pc
--   \password seakuda_wd      ... etc
--
-- Finally point each app at its role: config.ini [database] user = seakuda_<station>.

-- ===========================================================================
-- 1) The login roles
-- ===========================================================================
-- Guarded with IF NOT EXISTS so this file can be re-run after a change to the
-- GRANTs below; the GRANTs themselves are idempotent.
DO $$
DECLARE
    station text;
BEGIN
    FOREACH station IN ARRAY ARRAY['bs', 'pc', 'wd', 'hp', 'bc', 'ft', 'bi'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'seakuda_' || station) THEN
            EXECUTE format('CREATE ROLE %I WITH LOGIN', 'seakuda_' || station);
        END IF;
    END LOOP;
END
$$;

-- The apps use unqualified table names, so they need to see the schema.
GRANT USAGE ON SCHEMA public TO
    seakuda_bs, seakuda_pc, seakuda_wd, seakuda_hp, seakuda_bc, seakuda_ft, seakuda_bi;

-- ===========================================================================
-- 2) BS - apps/SkSB_BS (Seakuda Battery Sorter)
-- ===========================================================================
-- Reads the product/work-order catalog to decide what may be sorted, and writes
-- one bs_result per battery. It registers a battery as an item on first use.
GRANT SELECT ON
    public.employee,          -- offline_store.py:364 / :395
    public.model,             -- offline_store.py:384
    public.work_order,        -- offline_store.py:70 / :440
    public.item,              -- offline_store.py:533
    public.bs_result,         -- offline_store.py:564 (already tested?) / tab_history.py:96
    public.model_battery,     -- offline_store.py:59 / :69 / :417 (view)
    public.revision           -- shared/release.py:225 (release ledger, read at start-up)
  TO seakuda_bs;
GRANT INSERT ON public.item, public.bs_result TO seakuda_bs;   -- offline_store.py:143 / :571
GRANT USAGE ON SEQUENCE public.item_id_seq, public.bs_result_id_seq1 TO seakuda_bs;

-- ===========================================================================
-- 3) PC - apps/SkSB_PC (Seakuda Polarity Checker)
-- ===========================================================================
-- The polarity check refuses a battery that has not already passed BS, which is
-- why bs_result is read here as well as its own pc_result.
GRANT SELECT ON
    public.employee,          -- database.py:48
    public.item,              -- database.py:60
    public.model,             -- database.py:79
    public.work_order,        -- database.py:80
    public.model_battery,     -- database.py:78 (view)
    public.bs_result,         -- database.py:97 (must have passed BS)
    public.pc_result,         -- database.py:109 (already checked?)
    public.revision           -- shared/release.py:225 (release ledger)
  TO seakuda_pc;
GRANT INSERT ON public.pc_result, public.pc_image TO seakuda_pc;   -- database.py:131 / :137
GRANT USAGE ON SEQUENCE public.pc_result_id_seq1 TO seakuda_pc;

-- ===========================================================================
-- 4) WD - apps/SkSB_WD (Seakuda Welding Data Tool)
-- ===========================================================================
-- The only station that edits a row. It uploads the welder's export, and a unit
-- may be exported and uploaded again, so the header row is overwritten and the
-- detail rows are replaced - see the file header for the two lines.
GRANT SELECT ON
    public.employee,          -- database.py:84
    public.item,              -- database.py:100 / :122 / :190
    public.model,             -- database.py:110 / :130 / :195
    public.work_order,        -- database.py:195
    public.model_battery,     -- database.py:195 (view)
    public.wd_result,         -- database.py:164 / :232 (its own pass check)
    public.pc_result,         -- products.py:120 (per-product station check)
    public.bs_result,         -- products.py:121 (per-product station check)
    -- database.py:252 is DELETE ... WHERE wd_result_id: PostgreSQL needs SELECT on the
    -- columns a WHERE clause reads, not just DELETE, or the whole statement is refused.
    public.wd_detail,
    public.revision           -- shared/release.py:225 (release ledger)
  TO seakuda_wd;
GRANT INSERT ON public.wd_result, public.wd_detail TO seakuda_wd;   -- database.py:238 / :268
GRANT UPDATE ON public.wd_result TO seakuda_wd;                     -- database.py:240
GRANT DELETE ON public.wd_detail TO seakuda_wd;                     -- database.py:248
GRANT USAGE ON SEQUENCE public.wd_result_id_seq1 TO seakuda_wd;

-- ===========================================================================
-- 5) HP - apps/SkSB_HP (Seakuda HiPot Station)
-- ===========================================================================
-- Tests a finished unit by serial, so it needs no work-order or BOM data.
-- hp_detail is read for no other reason than its own insert: the app writes each
-- step with ON CONFLICT (hp_result_id, step) DO NOTHING, so re-uploading a pass
-- whose header is already there is not an error - and ON CONFLICT needs SELECT.
GRANT SELECT ON
    public.employee,          -- offline_store.py:231 / :259
    public.model,             -- offline_store.py:241 / :247
    public.item,              -- offline_store.py:247 / :304
    public.hp_result,         -- offline_store.py:343 / :438 (flush looks the header up again)
    public.hp_detail,         -- offline_store.py:352 / :451 (ON CONFLICT DO NOTHING)
    public.revision           -- shared/release.py:225 (release ledger, read at start-up)
  TO seakuda_hp;
GRANT INSERT ON public.hp_result, public.hp_detail TO seakuda_hp;   -- offline_store.py:335 / :349
GRANT USAGE ON SEQUENCE public.hp_result_id_seq TO seakuda_hp;

-- ===========================================================================
-- 6) BC - apps/SkSB_BC (Seakuda BC Assembly)
-- ===========================================================================
-- The assembly station: registers the product as an item and records what went
-- into it. It checks the BOM (bom_line), not the battery model, so unlike BS/PC
-- it needs no battery specs and no model_battery view; the serial shape comes from
-- shared/serials.py, not from a table.
GRANT SELECT ON
    public.model,             -- database.py:59 / :132
    public.employee,          -- database.py:93
    public.work_order,        -- database.py:105
    public.bom_line,          -- database.py:125
    public.item,              -- database.py:148 / :200
    public.composition,       -- database.py:205
    public.revision           -- shared/release.py:225 (release ledger)
  TO seakuda_bc;
GRANT INSERT ON public.item, public.composition TO seakuda_bc;   -- database.py:241 / :255 / :276
GRANT USAGE ON SEQUENCE public.item_id_seq, public.composition_id_seq TO seakuda_bc;

-- ===========================================================================
-- 7) FT - apps/SkSB_FT (Seakuda Functional Test)
-- ===========================================================================
-- Tests one unit per program and writes the run plus a row per step.
-- ft_result is granted SELECT for INSERT ... RETURNING id (database.py:109);
-- the app itself never reads the result tables back.
GRANT SELECT ON
    public.employee,          -- database.py:65
    public.item,              -- database.py:86
    public.model,             -- database.py:86
    public.ft_result,         -- database.py:109 (INSERT ... RETURNING id)
    public.revision           -- shared/release.py:225 (release ledger)
  TO seakuda_ft;
GRANT INSERT ON public.ft_result, public.ft_detail TO seakuda_ft;   -- database.py:109 / :123
GRANT USAGE ON SEQUENCE public.ft_result_id_seq TO seakuda_ft;

-- ===========================================================================
-- 8) BI - the Burn-In feed (no app in this repository)
-- ===========================================================================
-- The only role whose writes come from outside: a colleague's own software runs the
-- Burn-In rack, exports a CSV per run and inserts it here. The contract it codes
-- against is the column list in db/sql/migrations/burn_in_tables_migration.sql; the
-- privileges below are the other half of that contract.
--
-- bi_result is in the SELECT list for two reasons, both of which read as plain
-- INSERT at the call site: INSERT ... RETURNING id (the samples need the header id),
-- and the look-up that makes re-sending a run idempotent ("is this run already in?").
-- There is no UPDATE and no DELETE: a run is written once, after it ends, in one
-- transaction, and a wrong run is corrected by deleting it as postgres, deliberately.
GRANT SELECT ON
    public.employee,          -- the operator's badge number resolves to a name
    public.item,              -- the scanned serial resolves to item.id
    public.bi_result          -- INSERT ... RETURNING id / "already sent?" look-up
  TO seakuda_bi;
GRANT INSERT ON public.bi_result, public.bi_detail TO seakuda_bi;
GRANT USAGE ON SEQUENCE public.bi_result_id_seq TO seakuda_bi;

-- ===========================================================================
-- Deliberately not done
-- ===========================================================================
-- No ALTER DEFAULT PRIVILEGES. A station that gains a new table must be granted
-- it here, on purpose - that is the point of a per-station role, and a silent
-- blanket grant would quietly undo it. When you add a table any station reads,
-- add a line above.

-- ===========================================================================
-- Verify: this must print NO ROWS
-- ===========================================================================
-- Lists any write privilege that is not one of the fourteen expected inserts and
-- the two WD edits. Anything printed here is a mistake in the file above.
SELECT r.rolname AS station, c.relname AS object, p.priv AS unexpected_write
FROM pg_roles r
JOIN pg_class c
  ON c.relnamespace = 'public'::regnamespace
 AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('DELETE')) AS p(priv)
WHERE r.rolname ~ '^seakuda_'
  AND has_table_privilege(r.rolname, c.oid, p.priv)
  AND NOT (
        (p.priv = 'INSERT' AND (r.rolname, c.relname) IN (
             ('seakuda_bs', 'item'),        ('seakuda_bs', 'bs_result'),
             ('seakuda_pc', 'pc_result'),   ('seakuda_pc', 'pc_image'),
             ('seakuda_wd', 'wd_result'),   ('seakuda_wd', 'wd_detail'),
             ('seakuda_hp', 'hp_result'),   ('seakuda_hp', 'hp_detail'),
             ('seakuda_bc', 'item'),        ('seakuda_bc', 'composition'),
             ('seakuda_ft', 'ft_result'),   ('seakuda_ft', 'ft_detail'),
             ('seakuda_bi', 'bi_result'),   ('seakuda_bi', 'bi_detail')))
     OR (p.priv = 'UPDATE' AND (r.rolname, c.relname) = ('seakuda_wd', 'wd_result'))
     OR (p.priv = 'DELETE' AND (r.rolname, c.relname) = ('seakuda_wd', 'wd_detail'))
      )
ORDER BY 1, 2, 3;

-- And a read of what each station can write, for the record:
--   SELECT r.rolname, c.relname, p.priv
--     FROM pg_roles r
--     JOIN pg_class c ON c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p')
--     CROSS JOIN (VALUES ('INSERT'),('UPDATE'),('DELETE')) AS p(priv)
--    WHERE r.rolname ~ '^seakuda_' AND has_table_privilege(r.rolname, c.oid, p.priv)
--    ORDER BY 1, 2, 3;

-- ===========================================================================
-- SkSB_Main
-- ===========================================================================
-- It is a generic table editor (apps/SkSB_Main/database.py:123/142/165/185 build
-- SELECT/INSERT/UPDATE/DELETE for whatever table is picked, from pg_tables), so
-- it is equivalent to full read/write on all 18 tables and has no least-privilege
-- form. It keeps the existing wide "seakuda" role; only its Data tab is wide,
-- and that is the point of that app.
--
-- One asymmetry worth knowing (measured 2026-10-20 while retiring the legacy_* tables):
-- seakuda owns the *database* production_db, while the tables are owned by postgres. So
-- seakuda can DROP a table ("database owner" clears that check) but cannot ALTER one
-- ("must be owner of table"). Neither the station roles nor anything else should rely on
-- that: it is a property of how the database was created, not a designed privilege, and
-- the answer is still "run DDL as postgres".

-- ===========================================================================
-- Roll back (only after moving the apps back to "seakuda")
-- ===========================================================================
-- DROP OWNED BY seakuda_bs, seakuda_pc, seakuda_wd, seakuda_hp, seakuda_bc, seakuda_ft,
--                seakuda_bi;
-- DROP ROLE seakuda_bs, seakuda_pc, seakuda_wd, seakuda_hp, seakuda_bc, seakuda_ft,
--           seakuda_bi;
