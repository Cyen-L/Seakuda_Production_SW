-- ============================================================================
-- 多级装配（嵌套 BOM）新增两张表  (2026-10-06)
--
-- 场景：一个物理件会分多级装配，每级都是一个新的 product 实例（新 product_serial）：
--     17000026100001 (电池包) --装板子--> 90505126100001 (BUB) --装进UPS--> 90105026100001
-- 即：下一级的「组成部件」里，除了原始零件，还包含「上一级的子装配」。
--
-- 做法（丁）：
--   product_subassembly = BOM 层：某产品的 BOM 含某子产品、几个
--   unit_subassembly    = 实例层：某装配里实际装入了哪些子 unit
-- 说明：父子用 product_unit.id 关联（不是 serial 字符串）——链底那一级即使只带
--       battery_id 也能串联，且天然能接到 BS/PC/WD 的结果键。
--
-- 执行者：postgres（表 owner）。
-- ============================================================================

BEGIN;

-- BOM 层：产品包含子产品
CREATE TABLE product_subassembly (
    parent_product_id varchar(255) NOT NULL REFERENCES product(id) ON DELETE CASCADE,
    child_product_id  varchar(255) NOT NULL REFERENCES product(id),
    quantity          integer      NOT NULL DEFAULT 1,
    PRIMARY KEY (parent_product_id, child_product_id),
    CONSTRAINT ck_product_subassembly_quantity CHECK (quantity > 0),
    CONSTRAINT ck_product_subassembly_not_self CHECK (parent_product_id <> child_product_id)
);
CREATE INDEX idx_product_subassembly_child ON product_subassembly(child_product_id);

-- 实例层：装配里装入了哪些子 unit（子 unit 只能属于一个父装配）
CREATE TABLE unit_subassembly (
    parent_unit_id bigint NOT NULL REFERENCES product_unit(id) ON DELETE CASCADE,
    child_unit_id  bigint NOT NULL REFERENCES product_unit(id),
    PRIMARY KEY (parent_unit_id, child_unit_id),
    CONSTRAINT uq_unit_subassembly_child UNIQUE (child_unit_id),
    CONSTRAINT ck_unit_subassembly_not_self CHECK (parent_unit_id <> child_unit_id)
);

COMMIT;
