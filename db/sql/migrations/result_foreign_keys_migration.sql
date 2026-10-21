-- result_foreign_keys_migration.sql  (2026-10-20)
--
-- Make every result table refuse to lose its history when a row is deleted from item.
--
-- The five result tables pointed at item with three different behaviours:
--
--   bs_result / pc_result / wd_result   NO ACTION   (deleting the item is refused)
--   ft_result                           ON DELETE CASCADE
--   hp_result                           ON DELETE CASCADE
--
-- Nothing deletes items today, which is why this never showed. But the moment a repair or
-- tidy-up deletes a product, its FT and HiPot history would disappear silently while a
-- measured battery would refuse to be deleted - the worst of both: no protection where it
-- matters most, and no warning.
--
-- A result is a record of what happened; it does not stop existing when someone deletes the
-- thing it describes. So the two cascades go, and all five behave alike: the delete is
-- refused while a result row still names the item. Deleting an item then needs a deliberate
-- decision about its results, which is the point.
--
-- Rollback:
--   ALTER TABLE public.ft_result DROP CONSTRAINT fk_ft_result_item;
--   ALTER TABLE public.ft_result ADD CONSTRAINT fk_ft_result_item
--       FOREIGN KEY (item_id) REFERENCES public.item(id) ON DELETE CASCADE;
--   (same for hp_result on product_serial)
--
-- Run as postgres (the tables are owned by postgres):
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/result_foreign_keys_migration.sql
--
-- Safe to re-run: the constraints are dropped and re-created.

BEGIN;

ALTER TABLE public.ft_result DROP CONSTRAINT IF EXISTS fk_ft_result_item;
ALTER TABLE public.ft_result
    ADD CONSTRAINT fk_ft_result_item FOREIGN KEY (item_id) REFERENCES public.item(id);

ALTER TABLE public.hp_result DROP CONSTRAINT IF EXISTS fk_hp_result_item;
ALTER TABLE public.hp_result
    ADD CONSTRAINT fk_hp_result_item FOREIGN KEY (product_serial)
        REFERENCES public.item(serial);

COMMIT;
