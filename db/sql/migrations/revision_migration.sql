-- revision_migration.sql  (2026-10-20)
--
-- Revision tracking: one `revision` per released build of a station, stamped on every
-- result row that station writes. A revision bundles the station's software with its test
-- settings - changing either means releasing a new one - so a result row can be traced
-- back to the build and the parameters that produced it.
--
--   revision         the release ledger: one row per released revision, per station.
--   *_result.revision_ver   the revision the run was made under (bs/pc/wd/ft/hp).
--
-- The key is (station, ver) and ver is a whole number: revisions are numbered per station,
-- from 1 up, so BS rev 3 and HP rev 3 are different releases that happen to share a number.
-- A result row therefore cannot be joined to the ledger without naming its station:
--
--   JOIN revision r ON r.station = 'bs' AND r.ver = b.revision_ver
--
-- Note what is NOT here. settings_text was dropped on 2026-10-20 (the same day this file was
-- first written): the readable snapshot of a station's settings is not kept, only
-- settings_sha256, `changes` and git_ref. That works because the parameters that matter are
-- in the build (shared/data/battery_spec.json, the step tables) - but NOT the station's
-- config.ini, which holds HP's [hipot]/[ground] program and FT's [test] and is not in git.
-- For those, git_ref points at the tagged build and `changes` says what moved; if you ever
-- need the literal old program text, it is in the release folder on the station PC.
--
-- Why revision_ver is not a foreign key:
--   BS and HP run with the database unreachable and upload later from a local queue. A row
--   naming a revision the ledger does not hold would then fail the insert permanently - the
--   same failure mode as the hp_detail permission incident - and the queue would jam. The
--   stations check the ledger at start-up and warn instead.
--
-- Nullable, not NOT NULL: the rows already in the tables predate revision tracking, and the
-- previous build of each station is still in the field. NULL means "written before this
-- existed", never "unknown revision" - the stations refuse to start a test until config.ini
-- names one.
--
-- Rollback:
--   ALTER TABLE public.bs_result DROP COLUMN revision_ver;   (same for pc/wd/ft/hp)
--   DROP TABLE public.revision;
--
-- Run as postgres on the server (tables are owned by postgres; seakuda cannot ALTER):
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/revision_migration.sql
--
-- Safe to re-run: CREATE TABLE uses IF NOT EXISTS, each column add is guarded, the column
-- type change is a no-op once done, and the COMMENTs are idempotent.
--
-- schema.sql was edited by hand to match this migration, because no pg_dump was at hand on
-- the workstation that wrote it. After running this on the server, regenerate it once:
--   pg_dump ... > /tmp/schema_dump.sql && python db/sql/regenerate_schema.py /tmp/schema_dump.sql
-- If the diff against the committed file is empty, the generated truth agrees.

BEGIN;

-- ------------------------------------------------------------------- ledger ---
CREATE TABLE IF NOT EXISTS public.revision (
    station         character varying(8) NOT NULL,
    ver             integer NOT NULL,
    released_at     timestamp with time zone NOT NULL,
    git_ref         character varying(64),
    settings_sha256 character(64),
    changes         text,
    CONSTRAINT revision_pkey PRIMARY KEY (station, ver),
    CONSTRAINT ck_revision_station CHECK (((station)::text =
        ANY ((ARRAY['bs'::character varying, 'pc'::character varying,
                    'wd'::character varying, 'bc'::character varying,
                    'ft'::character varying, 'hp'::character varying])::text[]))),
    CONSTRAINT ck_revision_ver CHECK ((ver >= 1))
);

-- A ledger created before ver became a number (the first version of this file, same day)
-- cannot be reshaped in place: its key is a version string. Drop it and re-create, then let
-- seed_revisions.sql write the rows again - nothing referenced them yet.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'revision'
                  AND column_name = 'ver' AND data_type = 'character varying') THEN
        DROP TABLE public.revision;
        CREATE TABLE public.revision (
            station         character varying(8) NOT NULL,
            ver             integer NOT NULL,
            released_at     timestamp with time zone NOT NULL,
            git_ref         character varying(64),
            settings_sha256 character(64),
            changes         text,
            CONSTRAINT revision_pkey PRIMARY KEY (station, ver),
            CONSTRAINT ck_revision_station CHECK (((station)::text =
                ANY ((ARRAY['bs'::character varying, 'pc'::character varying,
                            'wd'::character varying, 'bc'::character varying,
                            'ft'::character varying, 'hp'::character varying])::text[]))),
            CONSTRAINT ck_revision_ver CHECK ((ver >= 1))
        );
    END IF;
END
$$;

COMMENT ON TABLE public.revision IS
    'One row per released revision of a station. A revision bundles the station''s software
     (git_ref) with the test settings it runs; `changes` says what moved since the previous
     one. The record of what was released - not the source of run-time parameters, which
     stay in the station''s config.ini.';

COMMENT ON COLUMN public.revision.station IS
    'Which station this revision belongs to: bs / pc / wd / bc / ft / hp. Revisions are
     numbered per station, so this is part of the key - ver alone means nothing.';

COMMENT ON COLUMN public.revision.ver IS
    'The number every result row of that station carries in revision_ver: 1, 2, 3 ... counted
     per station, never reused. A result row has no station column, so joining it to this
     table needs the station spelled out: r.station = ''bs'' AND r.ver = b.revision_ver.';

COMMENT ON COLUMN public.revision.released_at IS
    'When the revision was released into production - not when this row was entered.';

COMMENT ON COLUMN public.revision.git_ref IS
    'The commit or tag the station was built from (e.g. a1b2c3d or hp-3). The only link from
     a revision back to the code that produced it - keep it filled.';

COMMENT ON COLUMN public.revision.settings_sha256 IS
    'Fingerprint of the settings this release carries: shared/release.py hashes the station''s
     machine-independent config sections and the data files it ships (battery_spec.json, WD''s
     layouts). Each station recomputes it at start-up and reports a mismatch, which is how an
     edit that never became a release gets noticed.';

COMMENT ON COLUMN public.revision.changes IS
    'What changed since the previous revision of this station, in one line or two. The
     parameters themselves are in the build; this says what moved and why.';

-- ------------------------------------------------------- result-table column ---
DO $$
DECLARE
    target text;
BEGIN
    FOREACH target IN ARRAY ARRAY['bs_result', 'pc_result', 'wd_result',
                                  'ft_result', 'hp_result'] LOOP
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = target
                          AND column_name = 'revision_ver') THEN
            EXECUTE format('ALTER TABLE public.%I ADD COLUMN revision_ver integer', target);
        END IF;
        -- A column created earlier the same day as character varying becomes a number.
        IF EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = target
                      AND column_name = 'revision_ver'
                      AND data_type = 'character varying') THEN
            EXECUTE format('ALTER TABLE public.%I ALTER COLUMN revision_ver TYPE integer'
                           ' USING NULLIF(revision_ver, '''')::integer', target);
        END IF;
        EXECUTE format('COMMENT ON COLUMN public.%I.revision_ver IS %L', target,
            'The number of the revision this run was made under (public.revision.ver, for '
            'this table''s station - the ledger is keyed by (station, ver), so join with the '
            'station spelled out). NULL means the row was written before revision tracking '
            'existed (2026-10-20) - not an unknown revision: the stations refuse to start a '
            'test until their config.ini names one. Deliberately not a foreign key: BS and '
            'HP queue results while the database is unreachable, and an unregistered version '
            'must not make a measured result impossible to store.');
    END LOOP;
END
$$;

COMMIT;
