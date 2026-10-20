-- seed_master_data.sql — the catalogue a fresh database needs to be usable:
-- model, bom_line, employee and work_order.
--
-- serial_rule and battery_spec are NOT here: they belong to the software now
-- (shared/serials.py and shared/data/battery_spec.json), so a fresh database gets neither
-- table. See db/sql/migrations/drop_master_config_tables_migration.sql.
--
-- It deliberately holds NO production data: no item, no composition, no results.
-- Taken from production_db on 2026-10-07, in an order that satisfies the foreign
-- keys, as plain INSERTs so any SQL client can load it:
--
--   psql -d production_db -f db/sql/seed_master_data.sql
--
-- If the catalogue changes in production, regenerate this file.

BEGIN;

-- employee: 1 row(s)
INSERT INTO "employee" (id, name, bs_access, pc_access, wd_access, bc_access, ft_access, hp_access, active) VALUES ('LOCAL', 'Local', true, true, true, true, true, true, true);

-- model: 20 row(s)
INSERT INTO "model" (id, name, kind) VALUES ('410143', 'Pogo Pin Case Extrusion', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410025', 'PCBA (UPS)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410036', 'PCBA - Interface (48V Battery)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410022', 'SOC Board', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410028', 'PCBA (48V Battery)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410067', 'PCBA (BUB)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410141', 'PCBA (LCD)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410142', 'PCBA (2 Bay Charger)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410145', 'PCBA - WiFi LTE (2 Bay Charger)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410044', 'PCBA - Charging (Cradle)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('410038', 'PCBA (Standard Cradle)', 'part');
INSERT INTO "model" (id, name, kind) VALUES ('170000', 'BUB40-30', 'battery');
INSERT INTO "model" (id, name, kind) VALUES ('170004', 'BAT360-8', 'battery');
INSERT INTO "model" (id, name, kind) VALUES ('905021', '48V Battery', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('902051', 'LCD', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('905051', 'BUB', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('901050', 'UPS', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('902011', 'Smart Cradle', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('901155', '2 Bay Charger', 'product');
INSERT INTO "model" (id, name, kind) VALUES ('902012', 'Standard Cradle', 'product');

-- battery_spec: moved to shared/data/battery_spec.json (2 entries: 170000 four cells,
-- 170004 twenty-eight). Not a table any more.

-- bom_line: 16 row(s)
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('902051', '410141', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905021', '410036', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905021', '410022', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905021', '410028', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901050', '410025', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('902011', '410044', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('902011', '410143', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('902012', '410038', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901155', '410143', 2);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901155', '410044', 2);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901155', '410145', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901155', '410142', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905051', '410067', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('901050', '905051', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905021', '170004', 1);
INSERT INTO "bom_line" (parent_model_id, component_model_id, quantity) VALUES ('905051', '170000', 1);

-- work_order: 10 row(s)
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('260004', '905021', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_BAT04', '905051', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_BAT28', '905021', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_LCD', '902051', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_BUB', '905051', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_48BAT', '905021', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_UPS', '901050', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_SmartCradle', '902011', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_2BayCharger', '901155', 'PROCESSING');
INSERT INTO "work_order" (id, product_model_id, status) VALUES ('WO_StdCradle', '902012', 'PROCESSING');

COMMIT;
