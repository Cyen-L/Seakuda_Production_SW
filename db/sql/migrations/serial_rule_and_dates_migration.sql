-- serial_rule_and_dates_migration.sql  (2026-10-07)
--
-- Two small things that belong in the database rather than in each reader's head:
--
--   1. serial_rule - how long a serial is, per kind of model. The rule lived in the BC
--      station's config.ini, which is fine until a second station wants to check the
--      same thing (five copies, five chances to drift). Now it is one row per kind.
--
--   2. a stored production date on every timestamp a report groups by. The apps connect
--      with the station's timezone, but a dashboard, psql or a cron script has its own -
--      so `produced_time::date` answers "which day is this?" differently depending on who
--      asks. A stored date makes every reader agree, and it is indexable, which
--      produced_time::date is not.
--
-- Verified on PG 18.6: `AT TIME ZONE '<literal>'` IS accepted in a generated column
-- (it needs an immutable expression, and a constant zone qualifies). The zone is a site
-- fact: if the line ever moves, drop and re-add these columns - they are derived, so
-- nothing is lost.
--
-- Rehearsed on a scratch copy of production first; backup taken before applying:
--   backups/backup_pre_serial_rule_dates.dump
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/serial_rule_and_dates_migration.sql

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. The shape of a serial, per kind of model
-- ---------------------------------------------------------------------------
CREATE TABLE serial_rule (
    kind          varchar(16) PRIMARY KEY,
    prefix_length integer NOT NULL CHECK (prefix_length BETWEEN 1 AND 16),
    length        integer NOT NULL CHECK (length BETWEEN prefix_length AND 64),
    CONSTRAINT ck_serial_rule_kind CHECK (kind IN ('part', 'battery', 'product'))
);
COMMENT ON TABLE serial_rule IS
    'How a serial is shaped: the leading prefix_length digits are the model id, and the '
    'whole thing is `length` digits. The stations read this instead of each keeping its '
    'own copy of the rule.';
COMMENT ON COLUMN serial_rule.prefix_length IS
    'Leading digits that name a model - the model id, so all three kinds use 6.';

INSERT INTO serial_rule (kind, prefix_length, length) VALUES
    ('part',    6, 16),
    ('battery', 6, 16),
    ('product', 6, 23);

-- The catalogue must not contain a kind nobody wrote a rule for.
DO $$
DECLARE orphan text;
BEGIN
    SELECT string_agg(DISTINCT m.kind, ', ') INTO orphan
      FROM model m
     WHERE NOT EXISTS (SELECT 1 FROM serial_rule r WHERE r.kind = m.kind);
    IF orphan IS NOT NULL THEN
        RAISE EXCEPTION 'model.kind % has no serial_rule row', orphan;
    END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- 2. The local production date, derived from the timestamp reports group by
-- ---------------------------------------------------------------------------
ALTER TABLE bs_result ADD COLUMN produced_on date GENERATED ALWAYS AS
    ((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;
ALTER TABLE pc_result ADD COLUMN produced_on date GENERATED ALWAYS AS
    ((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;
ALTER TABLE wd_result ADD COLUMN produced_on date GENERATED ALWAYS AS
    ((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;
ALTER TABLE fc_result ADD COLUMN produced_on date GENERATED ALWAYS AS
    ((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;
ALTER TABLE wd_detail ADD COLUMN welding_on date GENERATED ALWAYS AS
    ((welding_time AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;
ALTER TABLE item ADD COLUMN registered_on date GENERATED ALWAYS AS
    ((registered_at AT TIME ZONE 'Asia/Kuala_Lumpur')::date) STORED;

COMMENT ON COLUMN bs_result.produced_on IS
    'Local production date. Group daily reports by this, not by produced_time::date - '
    'the answer must not depend on the session timezone of whoever is asking.';
COMMENT ON COLUMN pc_result.produced_on IS 'Local production date; see bs_result.produced_on.';
COMMENT ON COLUMN wd_result.produced_on IS 'Local production date; see bs_result.produced_on.';
COMMENT ON COLUMN fc_result.produced_on IS 'Local production date; see bs_result.produced_on.';
COMMENT ON COLUMN wd_detail.welding_on IS 'Local date of the weld; see bs_result.produced_on.';
COMMENT ON COLUMN item.registered_on IS
    'Local date the item was registered (BS for a battery, BC for a product).';

-- Daily reports ask for one date, so the date itself is worth an index.
CREATE INDEX idx_bs_result_produced_on ON bs_result (produced_on);
CREATE INDEX idx_pc_result_produced_on ON pc_result (produced_on);
CREATE INDEX idx_wd_result_produced_on ON wd_result (produced_on);
CREATE INDEX idx_fc_result_produced_on ON fc_result (produced_on);
CREATE INDEX idx_wd_detail_welding_on  ON wd_detail (welding_on);
CREATE INDEX idx_item_registered_on    ON item (registered_on);

GRANT SELECT, INSERT, UPDATE, DELETE ON serial_rule TO seakuda;

COMMIT;
