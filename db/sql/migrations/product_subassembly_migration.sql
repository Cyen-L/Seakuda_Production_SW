-- ============================================================================
-- Multi-level assembly (nested BOM): two new tables  (2026-10-06)
--
-- Scenario: one physical unit goes through several assembly levels, each level
-- being a new product instance (new product_serial):
--     17000026100001 (battery pack) --add board--> 90505126100001 (BUB) --into UPS--> 90105026100001
-- i.e. the components of a level include the sub-assemblies built at the
-- previous level, not just raw parts.
--
-- Approach:
--   product_subassembly = BOM layer: which sub-products a product's BOM contains, and how many
--   unit_subassembly    = instance layer: which sub-units were actually fitted into an assembly
-- Note: parent and child link through product_unit.id, not the serial string -
--       even the bottom level (which only carries battery_id) joins the chain,
--       and it connects naturally to the BS/PC/WD result keys.
--
-- Run as postgres (table owner).
-- ============================================================================

BEGIN;

-- BOM layer: a product contains sub-products
CREATE TABLE product_subassembly (
    parent_product_id varchar(255) NOT NULL REFERENCES product(id) ON DELETE CASCADE,
    child_product_id  varchar(255) NOT NULL REFERENCES product(id),
    quantity          integer      NOT NULL DEFAULT 1,
    PRIMARY KEY (parent_product_id, child_product_id),
    CONSTRAINT ck_product_subassembly_quantity CHECK (quantity > 0),
    CONSTRAINT ck_product_subassembly_not_self CHECK (parent_product_id <> child_product_id)
);
CREATE INDEX idx_product_subassembly_child ON product_subassembly(child_product_id);

-- Instance layer: which sub-units were fitted into an assembly (a sub-unit
-- belongs to at most one parent assembly)
CREATE TABLE unit_subassembly (
    parent_unit_id bigint NOT NULL REFERENCES product_unit(id) ON DELETE CASCADE,
    child_unit_id  bigint NOT NULL REFERENCES product_unit(id),
    PRIMARY KEY (parent_unit_id, child_unit_id),
    CONSTRAINT uq_unit_subassembly_child UNIQUE (child_unit_id),
    CONSTRAINT ck_unit_subassembly_not_self CHECK (parent_unit_id <> child_unit_id)
);

COMMIT;
