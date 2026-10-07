================================================================================
 方案：把「电芯型号」从 product 里拆出来（battery_model）
================================================================================
⚠️ 已被取代（2026-10-07）：本方案设计的 `battery_model` 表已并入 item/composition 结构——
   型号统一为 `model`（带 `kind`），电池规格另放 `battery_spec`，电池变成 `bom_line` 的一行。
   见 `db/sql/migrations/item_model_migration.sql`。下文仅作历史记录。
日期：2026-10-05
状态：**已实施（2026-10-05，脚本 battery_model_migration.sql）**；本文件保留为设计依据
      ⚠️ 后续设计已变更（2026-10-06）：product 170000/170004 已移除，battery_model 仅作型号；
      work_order 改指 905051/905021；并新增 product_part / product_subassembly（多级 BOM）与
      unit_subassembly。本文中"product 与 battery_model 同号""product 3 行"等表述**已过时**，
      仅作历史参考。当前结构见 README.md §4。
背景事实（用户确认）：
  - product 表现有的两行 BUB40-30(4) / BAT360-8(28) **其实是电芯型号**，不是成品。
  - 一个产品不会用不同型号；一个 unit/battery 必定对应一种或没有型号。
  - 型号信息既能从工单/产品得到，也能从电池条码/上游得到。
  - BS 已按 work order 做了防错，测试端不需要再"按电池自身型号兜错"。
================================================================================


1. 目标
--------------------------------------------------------------------------------
把「电芯型号（含测试阈值）」独立成一个实体，让：
  - 一个型号可被多个成品复用；
  - 成品可以不含电芯（可空）；
  - 阈值归属唯一、不再挂在"成品"上。


2. 目标结构（提案）
--------------------------------------------------------------------------------
  battery_model（新表，电芯型号）
      id (PK)
      name                         -- 型号名，如 BUB40 / BAT360
      cell_count                   -- ← 从 product 搬来（用户确认归型号）
      voltage_upper_limit / voltage_lower_limit
      resistance_upper_limit / resistance_lower_limit
      voltage_range_threshold / resistance_range_threshold
      holding_duration

  product（成品/半成品定义，保留表名）
      id (PK)                      -- 成品编号，如 905021 / 170000 / 170004
      battery_model_id (可空)       -- FK → battery_model
      （cell_count 与全部阈值列 **移出**；用户确认**不补 name**）

  work_order
      product_id (FK → product)     -- 指向该工单产出的成品/半成品

  关系：product ──N:1──▶ battery_model
  判定链：bs_result.battery_id → product_unit → work_order → product → battery_model → 阈值
  说明：bc_assembly **不加** product_id（成品型由 product_unit→work_order→product 派生）。
  编号说明：170000/170004 既是"型号"又是"成品/半成品"编号 —— 它们是**中间产品
     （intermediate product），也能作为最终商品出售**，所以 product 与 battery_model
     有意共用这串号；905021 是另一成品，自用型号 170004。

  实体澄清（2026-10-05，重要）：
    - **product_unit = 成品实例**：含 0 或 1 个电池（battery_id）+ n 个零部件（part_unit）。
    - 一个工单 → 一种成品型号，产出 **n 个同型号成品**（= n 行 product_unit）。
    - **bc_assembly** = 给成品分配序列号，与 product_unit **1:1** —— 结构不变。
    - **part_unit** = 零部件挂成品（= product_unit）—— 结构不变。
    - **fc_result** 挂 bc_assembly（按 product_serial）—— 结构不变（FC 在 BC 之后）。
    ⚠️ 早前"bc_assembly 要改成 N:1"的判断**作废**：那是把 product_unit 误当成"电池包"所致。


3. 列归属（一张表看清谁搬走）
--------------------------------------------------------------------------------
  列                             现状            去向
  ------------------------------ --------------- -----------------------
  id                             product(PK)     product 保留
  cell_count                     product         → battery_model
  voltage_upper_limit            product         → battery_model
  voltage_lower_limit            product         → battery_model
  resistance_upper_limit         product         → battery_model
  resistance_lower_limit         product         → battery_model
  holding_duration               product         → battery_model
  voltage_range_threshold        product         → battery_model
  resistance_range_threshold     product         → battery_model
  （新）name                     --              product / battery_model 各补
  （新）battery_model_id         --              product 新增（可空 FK）


4. 目标 DDL 草案（仅示意，不执行）
--------------------------------------------------------------------------------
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
      CONSTRAINT "ck_battery_model_cell_count"   CHECK ("cell_count" > 0),
      CONSTRAINT "ck_battery_model_voltage"      CHECK ("voltage_upper_limit" > "voltage_lower_limit"),
      CONSTRAINT "ck_battery_model_resistance"   CHECK ("resistance_upper_limit" > "resistance_lower_limit")
  );

  ALTER TABLE "product" ADD COLUMN "name" VARCHAR(255);
  ALTER TABLE "product" ADD COLUMN "battery_model_id" VARCHAR(255);
  ALTER TABLE "product" ADD CONSTRAINT "fk_product_battery_model"
      FOREIGN KEY ("battery_model_id") REFERENCES "battery_model"("id");
  ALTER TABLE "product"
      DROP COLUMN "cell_count",
      DROP COLUMN "voltage_upper_limit",
      DROP COLUMN "voltage_lower_limit",
      DROP COLUMN "resistance_upper_limit",
      DROP COLUMN "resistance_lower_limit",
      DROP COLUMN "holding_duration",
      DROP COLUMN "voltage_range_threshold",
      DROP COLUMN "resistance_range_threshold";

  -- bc_assembly 不加 product_id：成品型由 product_unit→work_order→product 派生
  -- （bs_result.pass 与视图 v_bs_verdict 曾加过，后确认 BS 不需要判定，已撤销）


5. 迁移现有数据（已按你确认的具体映射）
--------------------------------------------------------------------------------
  现状（2026-10-05 实测）：
    product：BAT360-8(cell_count 28)、BUB40-30(4)      ← 实为电芯型号
    work_order：260004→BAT360-8、WO_BAT04→BUB40-30、WO_BAT28→BAT360-8
    product_unit：53 颗（260004:10、WO_BAT04:26、WO_BAT28:17），全部有 battery_id
    bc_assembly：0 行（尚无成品序列号）

  最终映射（2026-10-05 确认）：
    battery_model（型号 2 行）：170000 = BUB40-30、170004 = BAT360-8
    product（成品/半成品 3 行）：905021 → 型号 170004；170000 → 型号 170000；170004 → 型号 170004
    work_order（3 行）：260004 → 905021；WO_BAT04 → 170000；WO_BAT28 → 170004
    ⚠️ 有意共用编号：170000/170004 既是"型号"又是"成品/半成品"编号 —— 它们是**中间产品
       （intermediate product），也能作为最终商品出售**。故 product 与 battery_model 同号
       是设计如此，不是笔误。

  迁移步骤（草案，仍不执行；需 postgres）：
    (1) CREATE TABLE battery_model（见第 4 节 DDL）
    (2) 灌型号（把原型号名放进 name，id 换成新编号）：
        INSERT INTO battery_model (id, name, cell_count, 阈值...)
        SELECT CASE id WHEN 'BAT360-8' THEN '170004' WHEN 'BUB40-30' THEN '170000' END,
               id, cell_count, 阈值...
        FROM product;
    (3) product 转成品表：加 battery_model_id；放 3 行：
        ('905021','170004'), ('170000','170000'), ('170004','170004')
    (4) 改工单：260004→905021、WO_BAT04→170000、WO_BAT28→170004
    (5) 删除 product 上的 8 个阈值列（cell_count + 7 阈值）
    ※ 迁移前后各备份一次（库含正式数据）。
    ⚠️ 顺序：改工单前，product 里必须先有 905021/170000/170004（FK 要求）。


6. BS 判定：**不适用（已撤销）**
--------------------------------------------------------------------------------
  **BS = Battery Sorting。BS 没有 pass/fail** —— 能进 bs_result 就说明已通过。
  因此：不需要"判定公式"、不需要快照 pass、也不需要判定视图。
  （曾一度加过 bs_result.pass + 视图 v_bs_verdict，后确认不需要，已撤销。）
  型号上的阈值仍然有用：供 BS 设备做分选/判定用。


7. 影响面（谁要跟着改）
--------------------------------------------------------------------------------
  - 应用/API：凡"要用型号阈值"的查询，经 product_unit→work_order→product→battery_model 取。
  - 看板/BI：metabase_queries.sql 里 BS 不再算 pass（BS 无判定）。
  - 文档：PostgreSQL.txt / schema.sql / ENGINEER_GUIDE / PROJECT_NOTES 已同步。
  - 备份：迁移前后各备份一次（含正式数据）。


8. （已撤销）原"派生判定会追溯变化"的担忧不成立
--------------------------------------------------------------------------------
  BS 根本不存判定（Battery Sorting，进表即通过），所以不存在"改阈值改变历史判定"的问题。
  此节作废。


9. 明确不做（避免走回头路）
--------------------------------------------------------------------------------
  - **不建 battery_unit(bs_id/pc_id/wd_id)**：battery_id 已是天然键且有唯一约束/外键，
    那三列只是把同一事实抄第二遍，还多一条写入路径、多一处并发。
    "一台电池一行看全链" 用 VIEW。
  - **不建 battery（物理电池实例）表**：其唯一价值是"按电池自身型号兜住装错料"，
    但 BS 已按 work order 防错，用不上。


10. 已确认 / 待确认
--------------------------------------------------------------------------------
  已确认（2026-10-05）：
    [x] product 不补 name
    [x] 905021 = 成品，其电池型号 = 170004
    [x] WO_BAT04 / WO_BAT28 也改指成品（170000 / 170004）—— 见下"最终映射"
    [x] 阈值不版本化
    [x] 没有"同一型号在不同成品下阈值不同"的情况 → 阈值只挂 battery_model 成立
  已确认（续）：
    [x] 最终映射：battery_model = 170000(BUB40-30)/170004(BAT360-8)；
        product = 905021→170004、170000→170000、170004→170004；
        work_order = 260004→905021、WO_BAT04→170000、WO_BAT28→170004
    [x] product 与 battery_model **有意共用编号**（170000/170004 是中间产品，也可作最终商品出售）
    [x] **product_unit = 成品实例**；bc_assembly 1:1、part_unit→成品、fc_result→bc_assembly **均不变**
    [x] BS=Battery Sorting 无判定 → 不加 pass/视图（曾加过，已撤销）
    [x] cell_count 留在型号（一个型号固定串数）
  待确认：
    [ ] 下一步：把本提案转成"可执行迁移脚本"（先给审，不直接动库）？
================================================================================
