-- ft_result.program - which test program judged the unit
--
-- FT used to be one program per app: config.ini named the model, and one 'ft' revision
-- sequence covered everything. Each release is now one program (one folder per test
-- type, model and revision: "Seakuda Functional Test - PCBA - 905051 - Rev1"), and the
-- revision ledger is keyed by that program, so a result row has to say which one it was.
--
-- The column holds the program's identity as the station builds it: 'pcba-905051' or
-- 'functional-905051'. The ledger station is 'ft-' || program. A NULL means the row was
-- written before this split (2026-12-09) and belongs to the old single 'ft' sequence -
-- the preflight check (#8) and every query that joins the ledger must keep that case.
--
-- Deliberately not a foreign key, for the same reason revision_ver is not: a result must
-- be storable while its release has not been registered yet.

ALTER TABLE public.ft_result
    ADD COLUMN IF NOT EXISTS program text;

COMMENT ON COLUMN public.ft_result.program IS
    'The FT test program that judged this run, <test_type>-<model> in lower case '
    '(pcba-905051). The revision ledger station is ''ft-'' || program. NULL means the '
    'row was written before 2026-12-09, under the single ''ft'' sequence.';
