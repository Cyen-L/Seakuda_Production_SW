-- item_model_migration.sql
-- One identity per thing with a barcode, and composition that carries time.
--
-- Replaces the per-station shape with:
--   model / battery_spec   <- part + battery_model + product   (one catalogue, kind-tagged)
--   bom_line               <- product_part + product_subassembly + product.battery_model_id
--                             (the battery becomes an ordinary BOM line)
--   item                   <- every barcoded thing: a part instance, a battery, a product
--   composition            <- part_unit + unit_subassembly + product_unit.battery_id,
--                             now with installed_at / removed_at so a component can be
--                             taken out and used again without losing where it has been
--
-- Why: a battery must be able to come out of one product and go into another, and a
-- replaced part must keep its history. The old shape had one row per unit, one row per
-- part (keyed by the barcode) and a battery column that was UNIQUE - all three make the
-- relation permanent and overwrite the past.
--
-- Printed serial numbers: bc_assembly (0 rows) is folded into item.serial.
--
-- Preflight, run 2026-10-07 against production_db, all clear:
--   product_unit 53 rows -> 53 battery items (53 distinct battery_id, 0 NULL)
--     battery_id prefix known in battery_model: 32; junk test values: 21 (those take the
--     battery model of their work order's product instead)
--   serial collisions with the catalogues: 0
--   product_part 13 + product_subassembly 1 + product.battery_model_id 2 = bom_line 16
--   part_unit 0, unit_subassembly 0, bc_assembly 0  -> composition starts empty
--   orphan results: 0 (the existing foreign keys already guarantee this)
--
-- Backup taken first: backups/backup_pre_item_model.dump
--
-- Run as postgres (the table owner), in the same window as the app release - the four
-- applications are rewritten to the new tables:
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/item_model_migration.sql
--
-- Rollback: the old tables are renamed, not dropped, so a full reversal is
--   BEGIN; <reverse of each step, or restore backup_pre_item_model.dump>; COMMIT;
-- The legacy tables can be dropped once the new shape has run in production for a while.

BEGIN;

-- ---------------------------------------------------------------------------
-- Guards: fail loudly rather than migrate a shape we have not accounted for.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM part_unit) OR EXISTS (SELECT 1 FROM unit_subassembly)
       OR EXISTS (SELECT 1 FROM bc_assembly) THEN
        RAISE EXCEPTION 'part_unit / unit_subassembly / bc_assembly are not empty; '
                        'this migration has no case for their rows yet';
    END IF;
    IF EXISTS (SELECT 1 FROM product_unit u
                LEFT JOIN work_order w ON w.id = u.wo_id
                LEFT JOIN product p ON p.id = w.product_id
               WHERE w.id IS NULL OR p.id IS NULL) THEN
        RAISE EXCEPTION 'a product_unit row has no work order or its work order has no '
                        'product; the battery model cannot be worked out for it';
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 1. Catalogue: part + battery_model + product -> model (+ battery_spec)
-- ---------------------------------------------------------------------------
CREATE TABLE model (
    id   varchar(255) PRIMARY KEY,          -- the 6-digit prefix, kept as-is
    name varchar(255) NOT NULL,
    kind varchar(16)  NOT NULL,
    CONSTRAINT ck_model_kind CHECK (kind IN ('part', 'battery', 'product'))
);
ALTER TABLE model ADD CONSTRAINT uq_model_id_kind UNIQUE (id, kind);

INSERT INTO model (id, name, kind)
SELECT id, name, 'part'    FROM part
UNION ALL
SELECT id, name, 'battery' FROM battery_model
UNION ALL
SELECT id, name, 'product' FROM product;

-- The columns that only a battery has. The composite key keeps them off other kinds.
CREATE TABLE battery_spec (
    model_id                   varchar(255) PRIMARY KEY,
    kind                       varchar(16) NOT NULL DEFAULT 'battery'
                               CHECK (kind = 'battery'),
    cell_count                 integer NOT NULL CHECK (cell_count > 0),
    voltage_upper_limit        numeric NOT NULL,
    voltage_lower_limit        numeric NOT NULL,
    resistance_upper_limit     numeric NOT NULL,
    resistance_lower_limit     numeric NOT NULL,
    holding_duration           numeric NOT NULL,
    voltage_range_threshold    numeric NOT NULL,
    resistance_range_threshold numeric NOT NULL,
    CONSTRAINT ck_battery_spec_voltage
        CHECK (voltage_upper_limit > voltage_lower_limit),
    CONSTRAINT ck_battery_spec_resistance
        CHECK (resistance_upper_limit > resistance_lower_limit),
    CONSTRAINT fk_battery_spec_model FOREIGN KEY (model_id, kind)
        REFERENCES model (id, kind) ON DELETE CASCADE
);

INSERT INTO battery_spec (model_id, cell_count, voltage_upper_limit, voltage_lower_limit,
                          resistance_upper_limit, resistance_lower_limit,
                          holding_duration, voltage_range_threshold,
                          resistance_range_threshold)
SELECT id, cell_count, voltage_upper_limit, voltage_lower_limit,
       resistance_upper_limit, resistance_lower_limit, holding_duration,
       voltage_range_threshold, resistance_range_threshold
FROM battery_model;

-- Spec BOM. A battery is a line like any other component, which is what retires
-- product.battery_model_id.
CREATE TABLE bom_line (
    parent_model_id    varchar(255) NOT NULL REFERENCES model (id) ON DELETE CASCADE,
    component_model_id varchar(255) NOT NULL REFERENCES model (id),
    quantity           integer NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (parent_model_id, component_model_id),
    CONSTRAINT ck_bom_line_not_self CHECK (parent_model_id <> component_model_id)
);

INSERT INTO bom_line (parent_model_id, component_model_id, quantity)
SELECT product_id, part_id, quantity             FROM product_part
UNION ALL
SELECT parent_product_id, child_product_id, quantity FROM product_subassembly
UNION ALL
SELECT id, battery_model_id, 1                   FROM product
 WHERE battery_model_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 2. Reality: every barcoded thing is an item
-- ---------------------------------------------------------------------------
CREATE TABLE item (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    serial        varchar(255) NOT NULL UNIQUE,   -- the scanned or printed barcode
    model_id      varchar(255) NOT NULL REFERENCES model (id),
    work_order_id varchar(255) REFERENCES work_order (id),
    registered_at timestamptz NOT NULL DEFAULT now(),
    registered_by varchar(255) REFERENCES employee (id) ON DELETE SET NULL
);
CREATE INDEX idx_item_model ON item (model_id);
CREATE INDEX idx_item_wo ON item (work_order_id);

-- ---------------------------------------------------------------------------
-- 3. Composition: who is inside whom, and when (append-only)
-- ---------------------------------------------------------------------------
CREATE TABLE composition (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    parent_item_id    bigint NOT NULL REFERENCES item (id) ON DELETE CASCADE,
    component_item_id bigint NOT NULL REFERENCES item (id),
    installed_at      timestamptz NOT NULL,
    installed_by      varchar(255) REFERENCES employee (id) ON DELETE SET NULL,
    removed_at        timestamptz,
    removed_by        varchar(255) REFERENCES employee (id) ON DELETE SET NULL,
    CONSTRAINT ck_composition_window
        CHECK (removed_at IS NULL OR removed_at >= installed_at),
    CONSTRAINT ck_composition_not_self CHECK (parent_item_id <> component_item_id)
);
CREATE INDEX idx_composition_parent ON composition (parent_item_id);
CREATE INDEX idx_composition_component ON composition (component_item_id);
-- A component is in at most one product at any time. Replacing or reusing a component
-- closes the old row with removed_at and opens a new one, so the history survives.
CREATE UNIQUE INDEX uq_composition_live ON composition (component_item_id)
    WHERE removed_at IS NULL;

-- ---------------------------------------------------------------------------
-- 4. Move the data
-- ---------------------------------------------------------------------------
-- Each old product_unit row was "a battery registration" whose printed serial had not
-- been assigned yet (bc_assembly is empty), so it becomes a battery item. LEFT JOINs on
-- purpose: a row that cannot resolve its battery model fails the NOT NULL instead of
-- being dropped silently.
INSERT INTO item (serial, model_id, work_order_id, registered_at)
SELECT u.battery_id,
       COALESCE(m.id, p.battery_model_id),
       u.wo_id,
       COALESCE((SELECT b.produced_time FROM bs_result b WHERE b.battery_id = u.battery_id),
                now())
FROM product_unit u
LEFT JOIN work_order w ON w.id = u.wo_id
LEFT JOIN product p ON p.id = w.product_id
LEFT JOIN model m ON m.kind = 'battery' AND m.id = left(u.battery_id, 6);

DO $$
DECLARE moved integer;
BEGIN
    SELECT count(*) INTO moved FROM item;
    IF moved <> (SELECT count(*) FROM product_unit) THEN
        RAISE EXCEPTION 'expected % items from product_unit, inserted %',
              (SELECT count(*) FROM product_unit), moved;
    END IF;
END $$;

-- composition: nothing to move (part_unit, unit_subassembly and bc_assembly are empty),
-- which the guard above enforces.

-- ---------------------------------------------------------------------------
-- 5. Point the results at the new identity
-- ---------------------------------------------------------------------------
ALTER TABLE bs_result DROP CONSTRAINT fk_bs_result_product_unit;
ALTER TABLE bs_result ADD CONSTRAINT fk_bs_result_item
    FOREIGN KEY (battery_id) REFERENCES item (serial);
ALTER TABLE pc_result DROP CONSTRAINT fk_pc_result_product_unit;
ALTER TABLE pc_result ADD CONSTRAINT fk_pc_result_item
    FOREIGN KEY (battery_id) REFERENCES item (serial);
ALTER TABLE wd_result DROP CONSTRAINT fk_wd_result_product_unit;
ALTER TABLE wd_result ADD CONSTRAINT fk_wd_result_item
    FOREIGN KEY (battery_id) REFERENCES item (serial);
ALTER TABLE fc_result DROP CONSTRAINT fk_fc_result_bc_assembly;
ALTER TABLE fc_result ADD CONSTRAINT fk_fc_result_item
    FOREIGN KEY (product_serial) REFERENCES item (serial) ON DELETE CASCADE;

-- ---------------------------------------------------------------------------
-- 6. Work order now names a model
-- ---------------------------------------------------------------------------
ALTER TABLE work_order DROP CONSTRAINT fk_work_order_product;
ALTER TABLE work_order RENAME COLUMN product_id TO product_model_id;
ALTER TABLE work_order ADD CONSTRAINT fk_work_order_product_model
    FOREIGN KEY (product_model_id) REFERENCES model (id);

-- ---------------------------------------------------------------------------
-- 7. Retire the old tables (renamed, not dropped, so this is reversible)
-- ---------------------------------------------------------------------------
ALTER TABLE product_unit       RENAME TO legacy_product_unit;
ALTER TABLE bc_assembly        RENAME TO legacy_bc_assembly;
ALTER TABLE part_unit          RENAME TO legacy_part_unit;
ALTER TABLE unit_subassembly   RENAME TO legacy_unit_subassembly;
ALTER TABLE part               RENAME TO legacy_part;
ALTER TABLE battery_model      RENAME TO legacy_battery_model;
ALTER TABLE product            RENAME TO legacy_product;
ALTER TABLE product_part       RENAME TO legacy_product_part;
ALTER TABLE product_subassembly RENAME TO legacy_product_subassembly;

-- ---------------------------------------------------------------------------
-- 8. Grants for the application role (it is DML-only)
-- ---------------------------------------------------------------------------
GRANT SELECT, INSERT, UPDATE, DELETE ON model, battery_spec, bom_line, item, composition
    TO seakuda;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO seakuda;

-- ---------------------------------------------------------------------------
-- 9. Say in the database what the two identities now mean
-- ---------------------------------------------------------------------------
COMMENT ON TABLE item IS
    'Every barcoded thing: a part instance, a battery, a product. One row per physical '
    'thing, whatever station registered it.';
COMMENT ON COLUMN item.serial IS
    'The scanned or printed barcode: <model id><date><running>, digits only. The model '
    'kind says what this row is (model.kind).';
COMMENT ON COLUMN item.work_order_id IS
    'The work order this item is being built for. NULL for a bought-in part.';
COMMENT ON TABLE composition IS
    'What is inside what, with time: one row per install. removed_at closes the row when '
    'the component comes out, so history is kept and a component can be used again.';
COMMENT ON COLUMN composition.removed_at IS
    'NULL while the component is still in the parent. uq_composition_live keeps a '
    'component in at most one parent at a time.';
COMMENT ON COLUMN bs_result.battery_id IS 'item.serial of the battery that was sorted.';
COMMENT ON COLUMN pc_result.battery_id IS 'item.serial of the battery that was checked.';
COMMENT ON COLUMN wd_result.battery_id IS 'item.serial of the battery that was welded.';
COMMENT ON COLUMN fc_result.product_serial IS 'item.serial of the product under test.';

COMMIT;
