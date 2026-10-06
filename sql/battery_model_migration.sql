-- battery_model_migration.sql
-- 把「电池型号(规格/阈值)」从 product 拆到 battery_model；product 变"成品/半成品定义"。
-- 单一事务，失败整体回滚。
--
-- 以 postgres 在服务器上执行：
--   sudo -u postgres psql -d production_db < battery_model_migration.sql
--   （注意：用 < 重定向，别用 -f ~/xxx.sql —— postgres 读不了家目录）
--
-- ⚠️ 执行前务必先备份（库里含正式数据）：
--   sudo /usr/local/bin/backup_production_db.sh
--
-- 预检（都应返回 0 行）：
--   SELECT id FROM product WHERE id NOT IN ('BAT360-8','BUB40-30');
--   SELECT id, product_id FROM work_order WHERE product_id NOT IN ('BAT360-8','BUB40-30');
--   SELECT count(*) FROM product_unit WHERE wo_id IS NULL;

BEGIN;

-- ---------------------------------------------------------------------------
-- 1) 型号表
-- ---------------------------------------------------------------------------
CREATE TABLE "battery_model" (
    "id" VARCHAR(255) NOT NULL,
    "name" VARCHAR(255),
    "cell_count" INTEGER NOT NULL,
    "voltage_upper_limit" DECIMAL(10,4) NOT NULL,
    "voltage_lower_limit" DECIMAL(10,4) NOT NULL,
    "resistance_upper_limit" DECIMAL(10,4) NOT NULL,
    "resistance_lower_limit" DECIMAL(10,4) NOT NULL,
    "holding_duration" DECIMAL(10,4) NOT NULL,
    "voltage_range_threshold" DECIMAL(10,4) NOT NULL,
    "resistance_range_threshold" DECIMAL(10,4) NOT NULL,
    PRIMARY KEY ("id"),
    CONSTRAINT "ck_battery_model_cell_count" CHECK ("cell_count" > 0),
    CONSTRAINT "ck_battery_model_voltage"    CHECK ("voltage_upper_limit" > "voltage_lower_limit"),
    CONSTRAINT "ck_battery_model_resistance" CHECK ("resistance_upper_limit" > "resistance_lower_limit")
);

-- ---------------------------------------------------------------------------
-- 2) 把现有 product 的规格灌成型号（name=原成品名，id=新型号编号）
-- ---------------------------------------------------------------------------
INSERT INTO "battery_model"
    ("id","name","cell_count",
     "voltage_upper_limit","voltage_lower_limit",
     "resistance_upper_limit","resistance_lower_limit",
     "holding_duration","voltage_range_threshold","resistance_range_threshold")
SELECT CASE "id" WHEN 'BAT360-8' THEN '170004'
                 WHEN 'BUB40-30' THEN '170000'
                 ELSE "id" END,
       "id",
       "cell_count","voltage_upper_limit","voltage_lower_limit",
       "resistance_upper_limit","resistance_lower_limit",
       "holding_duration","voltage_range_threshold","resistance_range_threshold"
FROM "product";

-- ---------------------------------------------------------------------------
-- 3) product 转"成品/半成品定义"
-- ---------------------------------------------------------------------------
ALTER TABLE "product" ADD COLUMN "battery_model_id" VARCHAR(255);

-- 先删掉 8 个规格列（否则新成品行会撞 NOT NULL）
ALTER TABLE "product"
    DROP COLUMN "cell_count",
    DROP COLUMN "voltage_upper_limit",
    DROP COLUMN "voltage_lower_limit",
    DROP COLUMN "resistance_upper_limit",
    DROP COLUMN "resistance_lower_limit",
    DROP COLUMN "holding_duration",
    DROP COLUMN "voltage_range_threshold",
    DROP COLUMN "resistance_range_threshold";

-- 放入 3 个成品/半成品（170000/170004 是中间产品，与型号同号；905021 是另一成品）
INSERT INTO "product" ("id","battery_model_id") VALUES
    ('905021','170004'),
    ('170000','170000'),
    ('170004','170004');

-- ---------------------------------------------------------------------------
-- 4) 工单改指新成品编号（必须在 product 新行就位之后）
-- ---------------------------------------------------------------------------
UPDATE "work_order" SET "product_id" = '905021' WHERE "id" = '260004';
UPDATE "work_order" SET "product_id" = '170000' WHERE "id" = 'WO_BAT04';
UPDATE "work_order" SET "product_id" = '170004' WHERE "id" = 'WO_BAT28';

-- ---------------------------------------------------------------------------
-- 5) 删掉旧的 product 行（BAT360-8 / BUB40-30），再加外键
-- ---------------------------------------------------------------------------
DELETE FROM "product" WHERE "id" IN ('BAT360-8','BUB40-30');
ALTER TABLE "product" ADD CONSTRAINT "fk_product_battery_model"
    FOREIGN KEY ("battery_model_id") REFERENCES "battery_model"("id");

-- ---------------------------------------------------------------------------
-- 6) 授权（表 owner 是 postgres；应用用 seakuda）
-- ---------------------------------------------------------------------------
GRANT SELECT, INSERT, UPDATE, DELETE ON "battery_model" TO "seakuda";

-- 注：曾在本脚本里加过 bs_result.pass（快照判定）+ 视图 v_bs_verdict；
--     后确认 BS = Battery Sorting 不需要判定，已撤销 —— 本脚本不再创建它们。

COMMIT;

-- 如果之后建了看板只读角色 dash_ro，记得：
--   GRANT SELECT ON "battery_model" TO dash_ro;
