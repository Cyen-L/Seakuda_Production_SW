# db/sql —— 数据库脚本

## 从零重建一个库（2026-10-07 实测通过）

在服务器上、以 `postgres` 身份，按这个顺序跑：

```bash
# 0) 角色（一次性；口令见 db/docs/PostgreSQL.txt 的 Installation 段）
#    CREATE ROLE seakuda LOGIN PASSWORD '...';
#    （六个工站的最小权限角色由第 4a 步的 station_roles.sql 建，不在这里）

# 1) 建库
sudo -u postgres createdb production_db

# 2) 表结构 —— 18 张业务表 + 1 个视图（model_battery）
sudo -u postgres psql -d production_db -f db/sql/schema.sql

# 3) 主数据 —— 型号 / BOM / 员工 / 工单
#    （序列号规则与电池规格不在这里：它们随软件走，见 shared/serials.py 与
#      shared/data/battery_spec.json）
sudo -u postgres psql -d production_db -f db/sql/seed_master_data.sql

# 3b) 可选：首批 revision 台账（想让 preflight 第 8 条从一开始就干净就跑它）
sudo -u postgres psql -d production_db -f db/sql/seed_revisions.sql

# 4) 授权 —— 分两种账号，别再一律用 seakuda
#    4a) 六个工站：各一个最小权限角色 seakuda_bs/pc/wd/hp/bc/ft
#        （每站只读、只写自己代码用到的表；只有 seakuda_wd 拿到 wd_result 的 UPDATE 与
#         wd_detail 的 DELETE —— 它重传同一颗电池时要覆盖头行、整批重插明细）。
#        脚本末尾的自检查询必须输出 0 行。跑完用 \password seakuda_<站> 逐个设口令，
#        再把每站 config.ini 的 [database] user 填成 seakuda_<站>。
sudo -u postgres psql -d production_db -f db/sql/station_roles.sql

#    4b) SkSB_Main：通用表编辑器（对任意表 SELECT/INSERT/UPDATE/DELETE），
#        没有最小权限形态 → 用宽权限的 seakuda
sudo -u postgres psql -d production_db -f db/sql/grant_app_privileges.sql
```

核对：

```bash
sudo -u postgres psql -d production_db -c \
  "select (select count(*) from model) as models,
          (select count(*) from bom_line) as bom_lines,
          (select count(*) from work_order) as work_orders"
# 期望 20 / 16 / 10（截至 2026-10-07；数量会随主数据变化）
```

**为什么是这三步**：`schema.sql` 只建表，`model` 这些目录表建出来是空的 —— 只跑它会得到
一个能连上、但选不出工单的库。`seed_master_data.sql` 补上目录。**生产数据（item /
composition / 各结果表）故意不在 seed 里**，重建出来就是干净的；老数据要留，就从备份
（`backups/*.dump`）恢复，而不是"重建"。

`schema.sql` 是 `pg_dump --schema-only` 导出后**去掉 psql 元命令**的纯 SQL，所以 pgAdmin
的 Query Tool、DBeaver 这类客户端都能导入。改了结构就重新导出，不要手改它。

## 文件

| 文件 | 用途 | 什么时候用 |
|---|---|---|
| `schema.sql` | 全库结构（18 张业务表 + 视图 `model_battery`，权威 DDL，**生成的，别手改**） | 建新库 |
| `regenerate_schema.py` | 重新生成 `schema.sql`（pg_dump 输出 → 去掉 `legacy_*` 与 psql 元命令） | 改完结构之后 |
| `import_ft_csvs.py` | 把 `temp/` 下测试程序导出的 CSV 导成 `ft_result` / `ft_detail` | 一次性；导入前 `ft_result` 必须是空的 |
| `import_tbi_ft.py` | 把 `temp/TBI/<product>/<stage>/<serial>-<time>.csv` 导入 `ft_result` / `ft_detail`（FUNCTIONAL / FINAL TEST- 1st / FINAL TEST- 2nd 对应 Functional / Final_First / Final_Second） | 可重跑；已存在的同一 `(item_id, produced_time)` 跳过 |
| `seed_master_data.sql` | 主数据：model / bom_line / employee / work_order | 建新库 |
| `seed_revisions.sql` | 首批 5 条 revision 台账（BS/PC/WD/FT/HP 各 ver=1，含 fingerprint 与 changes），幂等 | 跑完 revision_migration.sql 之后 |
| `grant_app_privileges.sql` | 给 `seakuda` 授权（含 `ALTER DEFAULT PRIVILEGES`） | 建新库 / 加表之后 |
| `station_roles.sql` | 六个工站各一个最小权限角色 `seakuda_bs/pc/wd/hp/bc/ft`（每站只读、只写自己用到的表；只有 `seakuda_wd` 拿到 `wd_result` 的 UPDATE 与 `wd_detail` 的 DELETE），外加外部 Burn-In 软件的 `seakuda_bi`（只能读 `employee/item/bi_result`、写 `bi_result/bi_detail`，无 UPDATE/DELETE）；`SkSB_Main` 继续用宽权限的 `seakuda` | 收紧工站权限时 / 加 BI 之后 |
| `preflight_checks.sql` | 只读数据预检（迁移前 / 改完主数据后都能跑；第 7 条会报出库里遗留的测试行） | 排障 / 做迁移前 |
| `dashboard_readonly_role.sql` | 看板只读角色 `dash_ro` | 装 Metabase / Grafana 时 |
| `ops_metrics.sql` | 趋势指标表（供 Grafana 画曲线） | 同上 |
| `migrations/` | **历史迁移**，全部已在 production_db 执行过 | 只读参考，别重跑 |

## migrations/ 里的历史

按时间顺序，每一条都记录了一次已执行的结构变更：

```
production_db_migration.sql        列改名 + CHECK + UNIQUE
optimize_schema.sql                索引 / NOT NULL / INTEGER→BIGINT / wd_detail 约束
pc_image_migration.sql             PC 图像拆到 pc_image
fk_result_product_unit.sql         结果表 → product_unit 外键
battery_model_migration.sql        拆出 battery_model
create_fc_tables.sql               建 fc_result / fc_detail
product_part_migration.sql         part 改为型号目录；新增 product_part(BOM)
product_quantity_name_migration.sql  qty→quantity；product 加 name
product_subassembly_migration.sql  新增 product_subassembly / unit_subassembly（多级装配）
part_unit_product_unit_migration.sql  part_unit 改锚 product_unit.id
comment_key_columns.sql            关键列注释（随 item/composition 退役）
timestamp_timezone_fix.sql         修正存量时间戳（差一个工站时区）
item_model_migration.sql           统一为 item / composition（model / bom_line 合并）
serial_rule_and_dates_migration.sql  序列号规则入库（serial_rule）+ 本地生产日生成列
bs_result_missing_cells_note.sql    bs_result 空数组的库内注释（历史遗留，别删那些行）
model_battery_view_migration.sql  视图 model_battery：某型号（含子成品）最终用哪颗电池
hipot_tables_migration.sql        HiPot 站（SkSB_HP）：hp_result / hp_detail + employee.hp_access
serial_length_default_migration.sql  product 23→20 位；length = 0 表示"用默认"（16/16/20）
battery_serial_14_migration.sql     电池 16→14 位；10 行多打字符的记录改回 14 位
battery_serial_14_id54_migration.sql  补改上一批漏下的那一行（id 54）；此后全库无 16 位
ft_tables_migration.sql              FC 站改名 FT；DROP 空的 fc_result / fc_detail，建
                                     ft_result / ft_detail（外键挂 item.id）；fc_access →
                                     ft_access；ops_metrics.fc_rows → ft_rows        ✅ 已执行
hp_detail_dcw_kind_migration.sql     hp_detail.test_kind 的 CHECK 从 (ACW,GB) 扩到
                                     (ACW,DCW,GB)（DC 耐压；app 侧 config.ini 配 kind）
revision_migration.sql               修订管理：新表 revision（发布台账：(station, ver)
                                     主键，git_ref / changes / settings_sha256）+
                                     五张结果表的整数 revision_ver 列。
                                     见 db/docs/revision_policy.md；参数入库的方案见
                                     db/docs/test_settings_proposal.md（未采纳）
drop_legacy_tables_migration.sql      删掉 9 张 legacy_*（item/composition 迁移的回滚
                                     快照）。不可逆，删前先 pg_dump；删后用
                                     VACUUM (ANALYZE) 补统计信息                    ✅ 已执行
drop_master_config_tables_migration.sql  删掉 battery_spec 与 serial_rule：两者已改为随
                                     软件发布（shared/data/battery_spec.json、
                                     shared/serials.py）。**必须在所有工站换新程序之后**
                                     再跑                                 ⬜ 待执行
result_foreign_keys_migration.sql    ft_result / hp_result 指向 item 的外键去掉
                                     ON DELETE CASCADE —— 删一台成品不该连带删掉它的
                                     测试历史。五张结果表现在行为一致         ⬜ 待执行
work_order_created_time_migration.sql  work_order 加 created_time timestamptz NOT NULL
                                     DEFAULT now()（存量行回填为执行时刻；同一行的
                                     created_date 已废弃且从未随构建发布）；
                                     BS 的工单下拉按它倒序、默认不选         ✅ 已执行
revision_app_version_migration.sql   revision 加 app_version varchar(20)：把
                                     apps/<App>/version.txt 的号码记进台账（10-20 的
                                     五行留 NULL）。只加列、不动数据；登记用
                                     db/ops/register_revision.py              ✅ 已执行
ft_detail_response_text_migration.sql  ft_detail.response 由 varchar(255) 放宽为 text：
                                     PCBA 程序第 21 步烧录固件时，Response 是
                                     STM32CubeProgrammer 的完整控制台日志（约 1.6 KB）。
                                     只放宽类型、不动存量行                        ✅ 已执行
burn_in_tables_migration.sql         Burn-In 站（外部软件直连，不在本仓库）：建
                                     bi_result / bi_detail。详情行按 (bi_result_id,
                                     sampled_at) 存，取值域（phase/run_status/各状态字）
                                     故意不加 CHECK，由 BI 软件的数据字典定义；
                                     对外接口说明见 db/docs/burn_in_feed.md      ✅ 已执行
```

导完 CSV 之后（`ft_result` 必须是空的，脚本自己会检查）：

```bash
# 口令从环境变量取；PGPASSWORD 没设时自动读 apps/SkSB_Main/config.ini
env\Scripts\python.exe db/sql/import_ft_csvs.py [csv-root]     # 默认 temp/

# 之后的 TBI 批次（可重复执行；先 --dry-run 看数量）
env\Scripts\python.exe db/sql/import_tbi_ft.py [csv-root] [--dry-run]  # 默认 temp/TBI
```

**改了结构之后**：跑一遍 `regenerate_schema.py` 把 `schema.sql` 重新导出来，和迁移脚本一起提交 ——
别手改 `schema.sql`（它是 `pg_dump` 生成的，手改下次导出就没了）：

```bash
pg_dump -h 192.168.100.2 -U postgres -d production_db --schema-only \
        --no-owner --no-privileges -f /tmp/schema_dump.sql
python db/sql/regenerate_schema.py /tmp/schema_dump.sql
```

最后一条之后，`product_unit` / `bc_assembly` / `part_unit` / `unit_subassembly` /
`part` / `battery_model` / `product` / `product_part` / `product_subassembly` 九张表
改名为 `legacy_*` 保留（回滚用）。**2026-10-20 已被 `drop_legacy_tables_migration.sql`
整批 DROP**（删前导出了 6 张非空表共 87 行到 `backups/legacy_before_drop_20261020/`），
所以库内现在只有 20 张表 + 视图 `model_battery`。

变更史与决策理由见根目录 `README.md` §5 / §6；交接细节见 `db/docs/PROJECT_NOTES.txt`。
