-- revision_app_version_migration.sql  (2026-11-06)
--
-- Adds the app's own version (apps/<App>/version.txt) to the release ledger.
--
-- A revision already names the software by git_ref and the settings by settings_sha256.
-- Neither says which version the build folder, version.txt beside the exe, and the
-- changelog call it - and those are the numbers people use when they talk about a
-- release ("V1.0.0"). One nullable column keeps the two readable side by side without
-- making the version the key: revisions stay numbered per station as (station, ver),
-- because a semver is only unique within one app.
--
-- Nullable on purpose: the five seeded rows (2026-10-20) predate version.txt
-- (2026-11-06), so any value filled in for them would be invented. NULL means "not
-- recorded", not "unknown version".
--
-- Safe to re-run: ADD COLUMN IF NOT EXISTS, and the COMMENT is idempotent.
--
-- Run as postgres (tables are owned by postgres; seakuda cannot ALTER):
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/revision_app_version_migration.sql
--
-- Rollback:
--   ALTER TABLE public.revision DROP COLUMN app_version;

BEGIN;

ALTER TABLE public.revision ADD COLUMN IF NOT EXISTS app_version character varying(20);

COMMENT ON COLUMN public.revision.app_version IS
    'The app''s own version at this release, as apps/<App>/version.txt records it (1.0.0).
     It sits next to git_ref: git_ref names the commit, this names the build the station
     showed and the changelog describes. NULL on the 2026-10-20 seed rows, which predate
     version.txt. Deliberately not part of the key - a version number is only unique
     within one app, while revisions are counted per station as (station, ver).';

COMMIT;
