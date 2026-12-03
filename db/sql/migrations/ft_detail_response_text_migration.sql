-- ft_detail_response_text_migration.sql  (2026-12-03)
--
-- ft_detail.response widens from varchar(255) to text.
--
-- The PCBA board program flashes the firmware at step 21 and records the programmer's
-- whole console log in the step's Response: about 1,600 characters per run
-- (STM32CubeProgrammer banner, device id, erase/download/verify progress, and the closing
-- "app programmed and verified" line). varchar(255) rejected the import with
-- "value too long for type character varying(255)".
--
-- Widening only: no row is touched, every existing value stays as it is.
--
-- Rollback (shortens the stored logs first, because the old type cannot hold them):
--   UPDATE public.ft_detail SET response = left(response, 255)
--    WHERE length(response) > 255;
--   ALTER TABLE public.ft_detail ALTER COLUMN response TYPE varchar(255);
--   COMMENT ON COLUMN public.ft_detail.response IS
--       'What the instrument answered, as the tester logged it.';
--
-- Run as postgres (tables are owned by postgres; seakuda cannot run DDL):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/ft_detail_response_text_migration.sql

ALTER TABLE public.ft_detail ALTER COLUMN response TYPE text;

COMMENT ON COLUMN public.ft_detail.response IS
    'What the instrument answered, as the tester logged it. text, because a '
    'firmware-programming step returns the programmer''s full console log (a few KB) '
    'rather than one line.';
